from types import SimpleNamespace
from app.taste_vector import compute_user_vector, MIN_SCORES_FOR_VECTOR, BASE_MOOD_OFFSET


def make_rel(computed_overall, genres=None, **score_axes):
    """Builds a plain object with the attributes compute_user_vector expects,
    matching the shape SQLAlchemy's named-tuple rows have — no DB needed."""
    defaults = {
        "score_story": None, "score_art": None, "score_sound": None,
        "score_characters": None, "score_enjoyment": None,
    }
    defaults.update(score_axes)
    return SimpleNamespace(computed_overall=computed_overall, genres=genres or [], **defaults)


def test_below_threshold_returns_none():
    """4 scored anime — one below MIN_SCORES_FOR_VECTOR (5) — must return None."""
    scored = [make_rel(8.0, ["Action"]) for _ in range(4)]
    assert len(scored) < MIN_SCORES_FOR_VECTOR
    result = compute_user_vector(scored, mood_tag_counts={}, tag_dim_map={})
    assert result is None

def test_at_threshold_returns_vector():
    """Exactly 5 scored anime with varied scores and genres — right at the
    threshold — must return a real vector."""
    scored = [
        make_rel(9.0, ["Action"]),
        make_rel(4.0, ["Romance"]),
        make_rel(8.0, ["Action"]),
        make_rel(6.0, ["Comedy"]),
        make_rel(7.0, ["Drama"]),
    ]
    result = compute_user_vector(scored, mood_tag_counts={}, tag_dim_map={})
    assert result is not None
    assert len(result) == 128


def test_identical_scores_no_tags_returns_none():
    """A user rating everything the exact same score, in the exact same genre,
    with no mood tags at all, produces an all-zero vector after mean-centering
    (every deviation from their own average is 0) — correctly returns None
    rather than a meaningless unit vector with no signal in it."""
    scored = [make_rel(7.0, ["Action"]) for _ in range(10)]
    result = compute_user_vector(scored, mood_tag_counts={}, tag_dim_map={})
    assert result is None


def test_mood_tags_populate_correct_dimensions():
    """A user with only 5 scores but real mood tag activity should still get
    a vector, and the mood segment (positions BASE_MOOD_OFFSET onward) should
    be non-zero at exactly the dimensions their tags were assigned to."""
    scored = [make_rel(8.0, ["Action"]), make_rel(3.0, ["Romance"]),
              make_rel(9.0, ["Action"]), make_rel(5.0, ["Comedy"]),
              make_rel(7.0, ["Drama"])]
    tag_dim_map = {"melancholy": BASE_MOOD_OFFSET, "slow-burn": BASE_MOOD_OFFSET + 1}
    mood_tag_counts = {"melancholy": 3, "slow-burn": 1}

    result = compute_user_vector(scored, mood_tag_counts, tag_dim_map)
    assert result is not None
    # The two mood dimensions this user actually tagged should be non-zero
    assert result[BASE_MOOD_OFFSET] != 0.0
    assert result[BASE_MOOD_OFFSET + 1] != 0.0
    # A tag they never used should stay exactly zero
    assert result[BASE_MOOD_OFFSET + 2] == 0.0