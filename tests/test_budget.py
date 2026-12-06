from zlr import reviewer

BASE = {"ctx": 65536, "slots": 4, "request": {"max_tokens": 1536}}


def test_single_sample_is_per_slot():
    assert reviewer.chunk_budget(BASE, 600) == 65536 // 4 - 600 - 1536


def test_samples_share_one_prompt_per_request():
    prof = dict(BASE, slots=6, samples=3)
    # two requests at once, each one prompt plus three outputs
    assert reviewer.chunk_budget(prof, 600) == 65536 // 2 - 600 - 3 * 1536


def test_samples_never_divide_by_zero():
    prof = dict(BASE, slots=2, samples=3)
    assert reviewer.chunk_budget(prof, 600) == 65536 - 600 - 3 * 1536
