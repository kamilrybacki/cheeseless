"""What is said to a role: no value of a hidden test gets across, and nobody speaks for the host."""

from __future__ import annotations

from sabotage import Case

BARRIER = "tests/test_barrier.py::"
EXAMPLE = f"{BARRIER}test_an_example_that_is_a_test"
PROJECT = "tests/test_project.py::"
PROMPTS = "tests/test_prompts.py::"
FORGED = f"{PROMPTS}test_no_program_no_hint_and_no_contract_can_do_it_either"
WORDS = "tests/isolation/test_words.py::"
QUOTES = f"{WORDS}test_an_answer_that_quotes_a_test_is_returned"
LOST = "not enough values to unpack"  # a letter that the test writer should have got
HEADING = "assert ['# "  # one that is not cheeseless's own

CASES = [
    # -- what counts as a copy -----------------------------------------------------------------
    Case(
        what="a plain word counts when the text marks it as a value",
        file="barrier.py",
        old="marked = sorted({mark for mark in marks if _size(mark) >= _MIN_CHARS})",
        new="marked = []",
        test=f"{EXAMPLE}[guillemets]",
        says="«apple»",
    ),
    Case(
        what="a line of code and an item of a list are marked, too",
        file="barrier.py",
        old=r"""    r"|^(?:[ ]{4}|\t|[ ]*(?:[-*+•]|\d+[.)])[ ])[ \t]*(?=(\S.*))",""",
        new='    r"|(?!)()",',
        test=f"{EXAMPLE}[code]",
        says="apple",
    ),
    Case(
        what="a date or an amount out of a line is a value",
        file="barrier.py",
        old=r"""for word in words if re.search(r"\d", word))""",
        new="for word in ())",
        test=f"{EXAMPLE}[a value out of a line]",
        says="1h75m",
    ),
    Case(
        what="a dash is a dash, however it is written",
        file="barrier.py",
        old='" ".join(_ESCAPED.sub(" ", text).translate(_DASHES).split())',
        new='" ".join(_ESCAPED.sub(" ", text).split())',
        test=f"{EXAMPLE}[a date with other dashes]",
        says="2026",
    ),
    Case(
        what="data that is only called id or reason is still data",
        file="barrier.py",
        old="return calls is not None and (not calls or call in calls)",
        new="return calls is not None",
        test=f"{EXAMPLE}[data that is called id]",
        says="client-7/kitchen",
    ),
    Case(
        what="a hidden file that Python cannot read is compared as a text",
        file="barrier.py",
        old="RecursionError, MemoryError):",
        new="RecursionError):",
        test=f"{BARRIER}test_a_file_that_python_cannot_read_is_a_text",
        says="MemoryError",
    ),
    Case(
        what="words of the project do not use up the values that a complaint names",
        file="project.py",
        old="        found = barrier.quoted(text, hidden, known, named=named)\n",
        new="        found = barrier.quoted(text, hidden, known, named=named)[:most]\n",
        test=f"{PROJECT}test_words_of_the_project_do_not_hide_a_value",
        says="Grey Seal",
    ),
    Case(
        what="the project mentions a number only if it has all of it",
        file="trees.py",
        old='texts, "-h", "-o", "-w")',
        new='texts, "-h", "-o")',
        test=f"{PROJECT}test_words_of_the_project_do_not_hide_a_value",
        says="31415926",
    ),
    Case(
        what="what the tests gave to the program is a hidden value",
        file="project.py",
        old='{**self.hidden_files(acceptance), "": self.trees.kept(f"inputs/{acceptance}")}',
        new="self.hidden_files(acceptance)",
        test=f"{PROJECT}test_what_a_test_makes_while_it_runs_is_a_hidden_value",
        says="Twin Oaks",
    ),
    # -- when it is compared -------------------------------------------------------------------
    Case(
        what="the host keeps what the tests gave to the program",
        file="loop.py",
        old='given(start).encode(errors="replace")\n            )',
        new='b""\n            )',
        test=QUOTES,
        says="something got out",
    ),
    Case(
        what="an answer may say what the spec said before, and not what it says since then",
        file="loop.py",
        old="self.task.gives_away(answer, acceptance, state.baseline, public=old)",
        new="self.task.gives_away(answer, acceptance, state.baseline)",
        test=QUOTES,
        says="AssertionError",
    ),
    Case(
        what="an answer is compared once more when it is delivered",
        file="loop.py",
        old="if mail.sender == WRITER and (values := self._given_away(mail.text)):",
        new="if mail.sender == WRITER and (values := []):",
        test=QUOTES,
        says="something got out",
    ),
    Case(
        what="what is new in the spec is compared with the tests",
        file="loop.py",
        old="        return public, task.gives_away(said, tests, baseline, most=50)\n",
        new="        return [], task.gives_away(said, tests, baseline, most=50)\n",
        test=QUOTES,
        says="something got out",
    ),
    Case(
        what="a value that comes back into the spec is named again",
        file="state.py",
        old="fresh, self.told = found - self.told, found",
        new="fresh, self.told = found - self.told, found | self.told",
        test="tests/test_state.py::"
        "test_a_hidden_value_in_the_spec_is_named_again_when_it_comes_back",
        says="Grey Seal",
    ),
    Case(
        what="a text for the coder is no input and no output of a test",
        file="loop.py",
        old="if bad := in_use or [value for value in in_files if value != text]:",
        new="if bad := [value for value in in_files if value != text]:",
        test=f"{WORDS}test_a_text_for_the_coder_that_is_a_value_is_returned",
        says=LOST,
    ),
    # -- the same tests in every run -----------------------------------------------------------
    Case(
        what="on a program that does nothing there are the same tests",
        file="loop.py",
        old='[*found, *(f"on a program that does nothing, {other}" for other in others)]',
        new="found",
        test=f"{WORDS}test_no_test_comes_and_goes",
        says="is missing",
    ),
    Case(
        what="in the scrambled run there are the same tests",
        file="loop.py",
        old="others = other_tests(state.names, third)",
        new="others = []",
        test=f"{WORDS}test_no_test_comes_and_goes",
        says=LOST,
    ),
    Case(
        what="on the coder's program there are the same tests",
        file="loop.py",
        old="if others := other_tests(self.state.names, report):",
        new="if others := []:",
        test="tests/isolation/test_any_language.py::test_a_name_that_gives_something_away",
        says=LOST,
    ),
    Case(
        what="a verdict does not tell in which order the tests are",
        file="prompts.py",
        old='for hint in sorted({" ".join(h.split()) for h in hints})]',
        new='for hint in dict.fromkeys(" ".join(h.split()) for h in hints)]',
        test=f"{PROMPTS}test_a_verdict_does_not_tell_in_which_order_the_tests_are",
        says="assert",
    ),
    # -- who is speaking -----------------------------------------------------------------------
    Case(
        what="what a broken run printed is indented",
        file="prompts.py",
        old="{'\\n\\n'.join(map(_printed, errors))}",
        new="{'\\n\\n'.join(errors)}",
        test=f"{FORGED}[a broken run]",
        says=HEADING,
    ),
    Case(
        what="an answer that comes back is marked as the test writer's own words",
        file="prompts.py",
        old="You wrote:\\n\\n{_said(text)}\\n\\n",
        new="You wrote:\\n\\n{text}\\n\\n",
        test=f"{FORGED}[a returned answer]",
        says=HEADING,
    ),
    Case(
        what="a command of the contract stays on its line",
        file="prompts.py",
        old='return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)',
        new="return text",
        test=f"{FORGED}[a command]",
        says=HEADING,
    ),
    Case(
        what="a change of the spec begins no line of its own",
        file="loop.py",
        old='news=clean(self.task.trees.diff(seen, state.spec)) if seen else "",',
        new='news=self.task.trees.diff(seen, state.spec) if seen else "",',
        test=f"{WORDS}test_nobody_can_speak_as_if_they_were_cheeseless",
        says="AssertionError",
    ),
    Case(
        what="of a box that was killed only bubblewrap's own words are repeated",
        file="sandbox.py",
        old='raise SandboxError(own or f"bubblewrap ended',
        new='raise SandboxError(message or f"bubblewrap ended',
        test=f"{WORDS}test_what_a_program_printed_when_its_box_was_killed",
        says="AssertionError",
    ),
]
