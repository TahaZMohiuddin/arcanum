import numpy as np
import logging
from collections import defaultdict
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, update
from app.database import AsyncSessionLocal
from app.models import User, UserAnimeRelationship, Anime, UserAnimeMoodTag, MoodTag
from app.constants import SYSTEM_USER_ID

logger = logging.getLogger(__name__)

# TODO Phase 6+: books/manga need their own vector column + GENRE_ORDER.
# Do NOT extend this one — cross-media genre overlap is partial and
# comparing an anime vector to a book vector is meaningless.
# --- Fixed-position segments (hardcoded, never reordered) ---
GENRE_ORDER = [
    "Action", "Adventure", "Comedy", "Drama", "Ecchi", "Fantasy",
    "Horror", "Mahou Shoujo", "Mecha", "Music", "Mystery", "Psychological",
    "Romance", "Sci-Fi", "Slice of Life", "Sports", "Supernatural", "Thriller"
]  # positions 0-17 — AniList-defined and stable, safe to hardcode

SCORE_AXES = ["score_story", "score_art", "score_sound", "score_characters", "score_enjoyment"]
# positions 18-22 — defined by our own scoring schema, safe to hardcode

# --- Variable-position segment (mood tags — product-extensible, needs stable dims) ---
BASE_MOOD_OFFSET = len(GENRE_ORDER) + len(SCORE_AXES)  # 23
VECTOR_DIM = 128
MOOD_DIM_CAPACITY = VECTOR_DIM - BASE_MOOD_OFFSET  # 105, enforced at assignment time

# --- Weights: sqrt(intended contribution), not the contribution itself ---
# With each segment L2-normalized before weighting, the final cosine similarity of
# two combined vectors is a weighted average of the three per-segment cosines,
# weighted by wi² (not wi) — a consequence of how vector norms compose under
# concatenation. Raw 0.40/0.20/0.40 as weights yields REALIZED contributions of
# ~44%/11%/44%, not 40/20/40. Taking sqrt(0.40)=0.632 and sqrt(0.20)=0.447 makes
# the realized contribution match the intended 40/20/40.
GENRE_WEIGHT = 0.632
SCORE_WEIGHT = 0.447
MOOD_WEIGHT  = 0.632

MIN_SCORES_FOR_VECTOR = 5    # below this: too sparse to mean anything, store NULL
MIN_SCORES_FOR_DISPLAY = 10  # Phase 3.4 TODO: gate the shown percentage at this bar,
                               # even though we compute/store at 5 — 2 shared shows
                               # can produce a meaningless "100% match"


def _normalize_segment(v: np.ndarray) -> np.ndarray:
    """L2-normalize one segment to unit length, BEFORE weighting.
    Genre scores live on roughly [-9, 9] after centering; mood frequencies on [0, 1].
    Without normalizing each segment to the same scale first, genre would dominate
    mood by ~2 orders of magnitude regardless of the weights applied after — the
    weights would be fiction. Normalize first, then weight, and the weights are real.
    """
    norm = np.linalg.norm(v)
    return v / norm if norm > 0 else v


async def assign_vector_dims(db: AsyncSession) -> int:
    """Give every approved mood tag lacking one a permanent vector_dim.
    Append-only: finds the current max assigned dim, hands out the next integers
    in slug order. Once assigned, a tag's dim never changes — tags added later,
    even alphabetically earlier ones, just get higher numbers. Call this at the
    start of every compute_taste_vectors() run so new tags get a slot first.
    """
    max_dim = (await db.execute(select(func.max(MoodTag.vector_dim)))).scalar()
    next_dim = (max_dim + 1) if max_dim is not None else BASE_MOOD_OFFSET

    unassigned = (await db.execute(
        select(MoodTag)
        .where(MoodTag.is_approved == True)
        .where(MoodTag.vector_dim.is_(None))
        .order_by(MoodTag.slug)
    )).scalars().all()

    assigned = 0
    for tag in unassigned:
        if next_dim >= VECTOR_DIM:
            logger.warning(
                f"Cannot assign vector_dim to '{tag.slug}' — {MOOD_DIM_CAPACITY} mood "
                f"slots exhausted. Increase VECTOR_DIM before adding more tags."
            )
            continue
        tag.vector_dim = next_dim
        next_dim += 1
        assigned += 1

    if assigned:
        await db.commit()
        logger.info(f"Assigned vector_dim to {assigned} new mood tag(s).")
    return assigned


async def fetch_tag_dim_map(db: AsyncSession) -> dict[str, int]:
    """{slug: vector_dim} for every approved, dimension-assigned tag.
    Call assign_vector_dims() first so new tags are included."""
    result = await db.execute(
        select(MoodTag.slug, MoodTag.vector_dim)
        .where(MoodTag.is_approved == True)
        .where(MoodTag.vector_dim.is_not(None))
    )
    return {slug: dim for slug, dim in result.all()}


def compute_user_vector(
    scored: list,
    mood_tag_counts: dict,
    tag_dim_map: dict[str, int],
) -> np.ndarray | None:
    """128-number taste fingerprint for one user.

    Layout: [0-17] genre, mean-centered · [18-22] score axes, centered · [23-127]
    mood tags, placed at each tag's permanent vector_dim (unused slots stay 0).

    Mean-centering is what makes this measure RELATIVE taste instead of raw
    positivity. Without it, a genre rated 4/10 still points the same direction as
    one rated 9/10 (just less far) — every user crowds into the same region of
    the space and everyone looks 85-95% compatible with everyone. Centering lets
    "below my own average" point away from "above my own average," which is what
    actually separates one person's taste from another's.

    Returns None below MIN_SCORES_FOR_VECTOR scored anime — not enough signal yet.
    """
    scored = [r for r in scored if r.computed_overall is not None]
    if len(scored) < MIN_SCORES_FOR_VECTOR:
        return None

    user_mean = float(np.mean([r.computed_overall for r in scored]))

    # --- Genre segment: avg (score - user's own mean) per genre ---
    genre_scores: dict[str, list[float]] = {g: [] for g in GENRE_ORDER}
    for rel in scored:
        if rel.genres:
            for genre in rel.genres:
                if genre in genre_scores:
                    genre_scores[genre].append(rel.computed_overall - user_mean)
                else:
                    logger.debug(f"Unrecognized genre '{genre}' — skipping")

    genre_vec = np.array([
        np.mean(s) if s else 0.0  # unwatched = neutral, not "disliked"
        for s in genre_scores.values()
    ], dtype=np.float32)
    genre_vec = _normalize_segment(genre_vec) * GENRE_WEIGHT

    # --- Score axis segment: centered on the user's own cross-axis mean ---
    # 0.0 fill for a never-scored axis = "at this user's average" = neutral.
    # Reads from `scored`, same list as the genre segment above, for consistency.
    # (Old 0.5 fill assumed a 0-1 scale; axes are actually 1-10, so 0.5 read as
    # "despises this axis" — fixed by centering instead of a fixed magic number.)
    raw = []
    for attr in SCORE_AXES:
        vals = [getattr(r, attr) for r in scored if getattr(r, attr) is not None]
        raw.append(float(np.mean(vals)) if vals else None)

    available = [v for v in raw if v is not None]
    if available:
        cross_mean = float(np.mean(available))
        score_vec = np.array([(v - cross_mean) if v is not None else 0.0 for v in raw], dtype=np.float32)
    else:
        score_vec = np.zeros(len(SCORE_AXES), dtype=np.float32)  # never used multi-axis — no signal here

    score_vec = _normalize_segment(score_vec) * SCORE_WEIGHT

    # --- Mood tag segment: raw counts placed at each tag's permanent dim ---
    # (Not count/total_tags — L2-normalizing right after makes any positive
    # scalar denominator a no-op on direction, so we skip computing it.)
    mood_vec = np.zeros(MOOD_DIM_CAPACITY, dtype=np.float32)
    for slug, count in mood_tag_counts.items():
        dim = tag_dim_map.get(slug)
        if dim is None:
            continue
        idx = dim - BASE_MOOD_OFFSET
        if 0 <= idx < MOOD_DIM_CAPACITY:
            mood_vec[idx] = count
    mood_vec = _normalize_segment(mood_vec) * MOOD_WEIGHT

    full_vec = np.concatenate([genre_vec, score_vec, mood_vec])
    if len(full_vec) != VECTOR_DIM:
        raise ValueError(f"Vector length {len(full_vec)} != VECTOR_DIM {VECTOR_DIM}")

    norm = np.linalg.norm(full_vec)
    if norm == 0:
        return None
    return full_vec / norm


async def compute_taste_vectors():
    """Recomputes taste_vector for every user with 5+ scored anime.
    Runs on Railway cron, NOT APScheduler — in-process scheduling loses its
    schedule on redeploy and would double-run under multiple replicas, which
    is especially bad for a full-table recompute.

    Two bulk reads → pure compute loop (zero DB calls, reads or writes) →
    bulk write phase. The old version wrote inside the loop; one failed write
    poisoned the session and crashed the final commit on every run after.
    """
    logger.info("Starting taste vector computation...")
    async with AsyncSessionLocal() as db:
        await assign_vector_dims(db)
        tag_dim_map = await fetch_tag_dim_map(db)
        logger.info(f"{len(tag_dim_map)} mood tag dimensions assigned")

        rels_result = await db.execute(
            select(
                UserAnimeRelationship.user_id,
                UserAnimeRelationship.computed_overall,
                UserAnimeRelationship.score_story,
                UserAnimeRelationship.score_art,
                UserAnimeRelationship.score_sound,
                UserAnimeRelationship.score_characters,
                UserAnimeRelationship.score_enjoyment,
                Anime.genres,
            ).join(Anime, Anime.id == UserAnimeRelationship.anime_id)
        )
        rels_by_user: dict = defaultdict(list)
        for rel in rels_result.all():
            rels_by_user[rel.user_id].append(rel)

        tags_result = await db.execute(
            select(UserAnimeMoodTag.user_id, MoodTag.slug,
                   func.count(UserAnimeMoodTag.mood_tag_id).label("cnt"))
            .join(MoodTag, MoodTag.id == UserAnimeMoodTag.mood_tag_id)
            .where(UserAnimeMoodTag.user_id != SYSTEM_USER_ID)
            .group_by(UserAnimeMoodTag.user_id, MoodTag.slug)
        )
        tags_by_user: dict = defaultdict(dict)
        for row in tags_result.all():
            tags_by_user[row.user_id][row.slug] = row.cnt

        user_ids = (await db.execute(select(User.id).where(User.id != SYSTEM_USER_ID))).scalars().all()

        now = datetime.now(timezone.utc)
        to_update, to_null = [], []
        computed = nulled = failed = 0

        for user_id in user_ids:
            try:
                vector = compute_user_vector(
                    rels_by_user.get(user_id, []),
                    tags_by_user.get(user_id, {}),
                    tag_dim_map,
                )
            except Exception as e:
                logger.error(f"Failed to compute vector for user {user_id}: {e}")
                failed += 1
                continue

            if vector is not None:
                to_update.append({"id": user_id, "taste_vector": vector.tolist(), "taste_vector_computed_at": now})
                computed += 1
            else:
                to_null.append(user_id)
                nulled += 1

        # Bulk write — two statements total, regardless of user count
        if to_update:
            await db.execute(update(User), to_update)  # SQLAlchemy 2.0 bulk UPDATE by PK
        if to_null:
            await db.execute(
                update(User).where(User.id.in_(to_null))
                .values(taste_vector=None, taste_vector_computed_at=None)
            )

        await db.commit()
        logger.info(f"Taste vector computation complete. {computed} computed, {nulled} nulled, {failed} failed.")