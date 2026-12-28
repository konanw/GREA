from grea.kernel.errors import said


def test_a_missing_key_is_said_in_words():
    try:
        {}["buildTarget"]
    except KeyError as error:
        assert said(error).startswith("The input has no 'buildTarget' (test_error_words.py:")
    assert said(ValueError("Use a fresh directory")) == "Use a fresh directory"
