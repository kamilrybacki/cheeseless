"""Take away one thing that keeps the tests and the program apart, or that keeps the user's
files safe, and watch the test for it fail. See ``sabotage/__init__.py``."""

from sabotage import Case

FILES = "tests/isolation/test_files.py"

CASES = [
    Case(
        what="the operator's repository runs none of its own hooks",
        file="trees.py",
        old="        return _run((*_NOTHING_RUNS, *args), {**os.environ, **(more or {})}, self.repo, data)",  # noqa: E501
        new="        return _run((*args,), {**os.environ, **(more or {})}, self.repo, data)",
        test=f"{FILES}::test_nothing_that_a_repository_brings_along_is_run",
        says="hook",
    ),
    Case(
        what="git compares files without the filters of the repository",
        file="trees.py",
        old='more = {"GIT_OPTIONAL_LOCKS": "0", **self._without_filters()}',
        new='more = {"GIT_OPTIONAL_LOCKS": "0"}',
        test=f"{FILES}::test_no_filter_of_the_repository_is_run",
        says="clean",
    ),
    Case(
        what="a link in the place of the contract is refused",
        file="project.py",
        old="            if place.is_symlink():",
        new="            if place.is_symlink() and False:",
        test=f"{FILES}::test_a_link_in_the_place_of_the_contract_is_never_followed",
        says="is a link",
    ),
    Case(
        what="the contract is written in the place of a file, not through its other name",
        file="operator.py",
        old=(
            "                place = folder / name\n"
            "                place.unlink(missing_ok=True)"
            "  # it may be a link, or have a second name elsewhere\n"
            '                with place.open("x", encoding="utf-8", errors="replace") as file:\n'
            '                    file.write(text.rstrip("\\n") + "\\n")\n'
        ),
        new='                (folder / name).write_text(text.rstrip("\\n") + "\\n", "utf-8", "replace")\n',  # noqa: E501
        test=f"{FILES}::test_a_file_with_a_second_name_elsewhere_is_replaced",
        says="spec.md",
    ),
    Case(
        what="off limits counts whole names and where a link leads",
        file="trees.py",
        old="    return any(all(a == b for a, b in zip(names, _parts(p), strict=False)) for p in places)",  # noqa: E501
        new="    return path in places",
        test=f"{FILES}::test_what_is_off_limits_is_so_in_every_spelling",
        says=".github",
    ),
    Case(
        what="a .gitattributes is not the coder's to add and cannot sit with the tests",
        file="trees.py",
        old='    return ".gitattributes" in _parts(path)',
        new="    return False",
        test=f"{FILES}::test_nobody_gives_git_orders_about_the_users_checkout",
        says=".gitattributes",
    ),
    Case(
        what="a tree too deep for the standard library is removed with rm",
        file="sandbox.py",
        old="        clear(place)",
        new="        shutil.rmtree(place)",
        test=f"{FILES}::test_folders_too_deep_for_python_do_not_end_the_work",
        says="recursion",
    ),
    Case(
        what="the test writer may change only the criteria in criteria.yaml",
        file="loop.py",
        old="            if getattr(contract, name) != getattr(agreed, name)",
        new="            if False",
        test=f"{FILES}::test_a_test_writer_cannot_have_a_program_printed",
        says="run",
    ),
]
