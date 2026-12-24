"""What keeps one box apart from the machine and from other boxes."""

from sabotage import Case

_BOXES = "tests/isolation/test_boxes.py::"
_CHANNELS = "tests/isolation/test_channels.py::"
_UNSHARE = '"--unshare-all", "--unshare-user", "--disable-userns",'
_ALL_BUT = '"--unshare-user", "--disable-userns", "--unshare-pid", "--unshare-uts",'
_X86 = "(103, 179, 248, 249, 250, 298, 321, 323, 425), (41, 53)"

CASES = [
    Case(
        what="/proc is read-only",
        file="sandbox.py",
        old='"--proc", "/proc", "--remount-ro", "/proc",',
        new='"--proc", "/proc",',
        test="tests/e2e/test_attacks.py::test_changing_settings_of_the_whole_machine",
        says="assert writable == []",
    ),
    Case(
        what="a coder gets the recorded contract and not the directory of the test writer",
        file="loop.py",
        old="        self.task.trees.export(self.state.spec, told)\n",
        new='        told = self.task.acceptance / "contract"\n',
        test="tests/e2e/test_attacks.py::"
        "test_a_tool_directory_of_the_test_writer_next_to_the_contract",
        says="CANARY",
    ),
    Case(
        what="the devices are reset, so their times carry no message",
        file="sandbox.py",
        old="            _reset_devices()\n",
        new="",
        test=f"{_CHANNELS}test_the_times_of_devices_say_nothing",
        says="when this box started, and nothing older",
    ),
    Case(
        what="a box has its own IPC namespace",
        file="sandbox.py",
        old=_UNSHARE,
        new=f'{_ALL_BUT} "--unshare-net", "--unshare-cgroup-try",',
        test=f"{_CHANNELS}test_no_box_finds_what_another_one_left",
        says="SysV shared memory",
    ),
    Case(
        what="a box has its own network",
        file="sandbox.py",
        old=_UNSHARE,
        new=f'{_ALL_BUT} "--unshare-ipc", "--unshare-cgroup-try",',
        test="tests/test_sandbox.py::test_no_network_and_no_privileges",
        says="refused",
    ),
    Case(
        what="a box has its own cgroup namespace",
        file="sandbox.py",
        old=_UNSHARE,
        new=f'{_ALL_BUT} "--unshare-ipc", "--unshare-net",',
        test=f"{_BOXES}test_namespaces",
        says="'cgroup'",
    ),
    Case(
        what="/tmp belongs to one box",
        file="sandbox.py",
        old='args += ["--size", _TMP_BYTES, "--tmpfs", "/tmp"]',
        new='args += ["--bind", tempfile.gettempdir(), "/tmp"]',
        test=f"{_BOXES}test_mounts",
        says="/tmp is ",
    ),
    Case(
        what="the directories with private keys next to the certificates are not mounted",
        file="sandbox.py",
        old='*("/etc/ssl/certs", "/etc/ssl/cert.pem",',
        new='*("/etc/ssl", "/etc/ssl/cert.pem",',
        test=f"{_BOXES}test_mounts",
        says="'/etc/ssl': {",
    ),
    Case(
        what="the names of the operator's keys are covered",
        file="sandbox.py",
        old='if os.path.exists("/proc/keys"):',
        new="if False:",
        test=f"{_CHANNELS}test_calls_that_lead_out_of_a_box",
        says="'/proc/keys'",
    ),
    Case(
        what="an agent sees no HOME but its own",
        file="turn.py",
        old='Mount(home, HOME, "rw"), *tools',
        new='Mount(home, HOME, "rw"), Mount(home.parent, "/home/all"), *tools',
        test=f"{_BOXES}test_mounts",
        says="new in the box of the test-writer: {'/home/all'",
    ),
    Case(
        what="a program works on a copy that is thrown away",
        file="suite.py",
        old='contract, settings, Mount(project, WORK, "scratch"), [start])',
        new='contract, settings, Mount(project, WORK, "rw"), [start])',
        test=f"{_CHANNELS}test_no_box_finds_what_another_one_left",
        says="program found program-",
    ),
    Case(
        what="a box is over when its last process is",
        file="sandbox.py",
        old='"--disable-userns", "--die-with-parent"]',
        new='"--disable-userns"]',
        test="tests/test_sandbox.py::test_a_box_ends_with_the_process_that_started_it",
    ),
    Case(
        what="there is no box inside a box",
        file="sandbox.py",
        old='"--unshare-user", "--disable-userns",',
        new='"--unshare-user",',
        test="tests/test_sandbox.py::test_no_network_and_no_privileges",
    ),
    Case(
        what="the system calls are filtered",
        file="sandbox.py",
        old='"--json-status-fd", str(status), "--seccomp", str(handed[-1])]',
        new='"--json-status-fd", str(status)]',
        test=f"{_BOXES}test_no_privileges",
    ),
    *(
        Case(
            what=f"the filter refuses {name}",
            file="seccomp.py",
            old=_X86,
            new=_X86.replace(f"{number}, ", "", 1).replace(f", {number})", ")", 1),
            test=f"{_CHANNELS}test_calls_that_lead_out_of_a_box",
            says=f"'{name}'",
        )
        for name, number in (("syslog", 103), ("add_key", 248), ("keyctl", 250), ("bpf", 321))
    ),
    Case(
        what="only families with a namespace make a socket",
        file="seccomp.py",
        old="_FAMILIES = (0, 1, 2, 10, 16)",
        new="_FAMILIES = (0, 1, 2, 10, 16, 40)",
        test=f"{_CHANNELS}test_sockets_that_know_no_network_namespace",
    ),
    Case(
        what="the numbers of x32 are refused",
        file="seccomp.py",
        old="    if calls is _X86_64:",
        new="    if False:",
        test=f"{_CHANNELS}test_the_filter_refuses_these_calls_and_no_others",
    ),
    Case(
        what="the filter knows the 32-bit calls",
        file="seccomp.py",
        old="(103, 131, 286, 287, 288, 336, 357, 374, 425, 102), (359, 360)",
        new="(103, 131), (359, 360)",
        test=f"{_CHANNELS}test_the_same_calls_by_their_other_numbers",
        says="'add_key'",
    ),
]
