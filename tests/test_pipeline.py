#!/usr/bin/env python3
"""
test_pipeline.py -- fixture test for the whole declutter pipeline.

Build a deliberately messy folder in a temp directory, run probe -> survey ->
execute -> verify against it, and assert every safety rule the scripts claim
to enforce. No mocking: the real scripts run as subprocesses on a real tree.

    "The first rule of Fight Club is: you do not talk about Fight Club."
        -- Fight Club

    The first rule of execute.py is: you do not call unlink. The last assertion
    in this file reads the executor's source to make sure nobody ever does.

Run it with:
    python3 tests/test_pipeline.py

It prints ALL PASSED or raises on the first failed assertion.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile


# Path to the scripts under test, relative to this file.
S = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run(*cmd, ok=True):
    """Run a pipeline script with the current interpreter.

    With ok=True (the default) a non-zero exit aborts the test with the
    script's output. With ok=False the CompletedProcess is returned so the
    caller can assert on the exit code itself.
    """
    r = subprocess.run([sys.executable, *cmd], capture_output=True, text=True)
    if ok and r.returncode != 0:
        raise SystemExit(f"FAILED: {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r


def w(p, data=b"x"):
    """Write bytes to path p, creating parent directories as needed."""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


# ---------------------------------------------------------------------------
# The test
# ---------------------------------------------------------------------------

def main():
    tmp = tempfile.mkdtemp(prefix="declutter-test-")
    T = os.path.join(tmp, "target")          # the folder being cleaned
    W = os.path.join(T, "_declutter")        # the pipeline's work directory

    # -- Build the fixture -------------------------------------------------
    #
    # Each item exists to exercise one rule: a duplicate pair, a secret by
    # name, a secret by content, a dependency dir nested in a project, a
    # collision at the destination, a dead symlink, an empty directory.
    w(f"{T}/report.pdf", b"pdf-A" * 100)
    w(f"{T}/report copy.pdf", b"pdf-A" * 100)            # exact duplicate of report.pdf
    w(f"{T}/Screenshot 2025-01-01 at 1.png", b"png1")
    w(f"{T}/notes.txt", b"hello")
    w(f"{T}/.env", b"TOKEN=abc")                          # secret by name
    w(f"{T}/proj/main.py", b"print(1)")
    w(f"{T}/proj/venv/lib/site.py", b"site" * 1000)       # dependency bloat inside a project
    w(f"{T}/proj/id_rsa",                                 # secret by content
      b"-----BEGIN RSA PRIVATE KEY-----\nAAAA\n-----END RSA PRIVATE KEY-----\n")
    w(f"{T}/Archive/old.txt", b"old")
    w(f"{T}/1Password Export.1pif/data.1pif",             # password-manager export: flagged by
      b'{"title":"x","secureContents":{"password":"y"}}')  #   directory name and by content
    w(f"{T}/Domain Transfer.rtf",                         # EPP codes in prose: flagged by content
      b"Domain Name\tAuthorization\npacketqueue.net\tAB12CD34\n")
    w(f"{T}/Consent.txt", b"I give my authorization to the school.")  # must NOT be flagged
    w(f"{T}/Archive/report.pdf", b"different")            # collides with the moved report.pdf
    os.symlink("/nonexistent", f"{T}/dead-link")
    os.makedirs(f"{T}/Photos", exist_ok=True)
    os.makedirs(f"{T}/Nest", exist_ok=True)                # directory whose move row repeats its own name

    # -- Stage 1 and 2: probe, survey --------------------------------------
    run(f"{S}/probe.py", T, "--work", W)
    w(f"{T}/Library/app.db", b"app-managed" * 50)       # excluded tree: never inventoried
    w(f"{T}/into-excluded.txt", b"filed into Library")   # moved INTO the excluded tree later
    run(f"{S}/survey.py", T, "--work", W, "--exclude", "Library")
    assert "Library/" not in open(f"{W}/manifest.tsv").read(), "excluded tree was inventoried"
    assert "Library" not in open(f"{W}/toplevel.tsv").read(), "excluded tree in toplevel.tsv"

    # The probe takes the same list: an excluded tree is neither walked nor
    # classified. Probe into a scratch work dir so the real probe.json stays.
    w(f"{T}/Library/.git/HEAD", b"ref: refs/heads/main")
    W2 = tempfile.mkdtemp(prefix="declutter-probe-")
    run(f"{S}/probe.py", T, "--work", W2)
    whole = json.load(open(f"{W2}/probe.json"))
    run(f"{S}/probe.py", T, "--work", W2, "--exclude", "Library")
    part = json.load(open(f"{W2}/probe.json"))
    shutil.rmtree(W2)
    assert "Library" in whole["git_repos"], whole
    assert "Library" not in part["git_repos"], "probe classified an excluded entry"
    assert part["file_count"] == whole["file_count"] - 1, "probe walked an excluded tree"
    assert part["entry_count"] == whole["entry_count"] - 1, part
    assert part["excluded"] == ["Library"], part
    os.remove(f"{T}/Library/.git/HEAD"); os.rmdir(f"{T}/Library/.git")

    summary = json.load(open(f"{W}/summary.json"))
    assert summary["duplicate_groups"] == 1, summary
    assert summary["secret_candidates"] >= 2, summary

    secrets = open(f"{W}/secrets.tsv").read()
    assert ".env" in secrets and "proj/id_rsa" in secrets, secrets
    assert "1Password Export.1pif/data.1pif\tname+dir+content" in secrets, secrets
    assert "Domain Transfer.rtf\tcontent" in secrets, secrets
    assert "Consent.txt" not in secrets, secrets
    assert "proj/venv" in open(f"{W}/bloat.tsv").read()

    # -- A hand-written mapping standing in for the planner ----------------
    with open(f"{W}/mapping.tsv", "w") as f:
        f.write("action\tsource\tdestination\treason\n")
        f.write("move\treport.pdf\tArchive\tcollides with existing Archive/report.pdf\n")
        f.write("delete\treport copy.pdf\t\texact dup of report.pdf\n")
        f.write("move\tScreenshot 2025-01-01 at 1.png\tScreenshots/2025\t\n")
        f.write("keep\tnotes.txt\t\tactive\n")
        f.write("vault\t.env\t\tsecret\n")
        f.write("vault\tproj/id_rsa\t\tprivate key\n")
        f.write("delete\tproj/venv\t\tdependency dir\n")
        f.write("move\tproj\tCode\tproject\n")
        f.write("delete\tdead-link\t\tdead symlink\n")
        f.write("move\tPhotos\tMedia\tempty dir\n")
        f.write("vault\t1Password Export.1pif\t\tpassword export\n")
        f.write("vault\tDomain Transfer.rtf\t\tEPP codes\n")
        f.write("keep\tConsent.txt\t\tnot a secret\n")
        f.write("keep\tLibrary\t\texcluded from the survey; must still be a valid row\n")
        f.write("move\tinto-excluded.txt\tLibrary/filed\tmoved into an excluded tree; verify must follow it\n")
        f.write("move\tNest\tOld/Nest\tnests as Old/Nest/Nest; executor must warn\n")

    # -- Rule: a dry run changes nothing -----------------------------------
    before = sorted(os.listdir(T))
    r = run(f"{S}/execute.py", "--work", W)
    assert sorted(os.listdir(T)) == before, "dry run changed the tree"
    assert "WARN" in r.stdout and "Old/Nest/Nest" in r.stdout, "nested-destination warning missing"

    # -- Rule: bad rows are rejected before anything runs ------------------
    bad = f"{W}/bad.tsv"

    # A plan that files into Staging/ while staging staging/ is refused on a
    # case-insensitive filesystem (the two names are one directory there).
    os.makedirs(f"{T}/staging", exist_ok=True)
    open(bad, "w").write("action\tsource\tdestination\treason\n"
                         "move\tnotes.txt\tStaging\t\ndelete\tstaging\t\tshell\n")
    r = run(f"{S}/execute.py", "--work", W, "--mapping", bad, "--apply", ok=False)
    if os.path.exists(f"{T}/STAGING"):                   # case-insensitive filesystem
        assert r.returncode == 2 and "ignoring case" in r.stdout, "case collision was not refused"
        assert os.path.exists(f"{T}/notes.txt"), "refused plan still moved something"
    os.rmdir(f"{T}/staging")

    open(bad, "w").write("action\tsource\tdestination\treason\nmove\t../escape\tX\t\n")
    r = run(f"{S}/execute.py", "--work", W, "--mapping", bad, "--apply", ok=False)
    assert r.returncode == 2 and sorted(os.listdir(T)) == before, "path escape was not rejected"

    open(bad, "w").write("action\tsource\tdestination\treason\nnuke\tnotes.txt\t\t\n")
    r = run(f"{S}/execute.py", "--work", W, "--mapping", bad, "--apply", ok=False)
    assert r.returncode == 2, "unknown action was not rejected"

    # -- Stage 6: apply for real -------------------------------------------
    run(f"{S}/execute.py", "--work", W, "--apply")

    # Collision: the incoming file gets " (2)" and the existing one is untouched.
    assert os.path.exists(f"{T}/Archive/report (2).pdf"), "collision suffix not applied"
    assert (os.path.exists(f"{T}/Archive/report.pdf")
            and open(f"{T}/Archive/report.pdf", "rb").read() == b"different"), "overwrote!"

    # Delete stages into the review folder, preserving the relative path.
    assert os.path.exists(f"{T}/_Review-Before-Trash/report copy.pdf"), "delete did not stage"
    assert os.path.exists(f"{T}/_Review-Before-Trash/proj/venv/lib/site.py"), "nested delete lost relative path"

    # Deepest-first ordering: the venv left before its parent project moved.
    assert (os.path.exists(f"{T}/Code/proj/main.py")
            and not os.path.exists(f"{T}/Code/proj/venv")), "child not routed before parent"

    # Vault flattens the relative path into the name.
    assert os.path.exists(f"{T}/_Vault/.env") and os.path.exists(f"{T}/_Vault/proj__id_rsa"), "vault naming"

    # Plain moves, keeps, and the odd cases.
    assert os.path.exists(f"{T}/Screenshots/2025/Screenshot 2025-01-01 at 1.png")
    assert os.path.exists(f"{T}/notes.txt")
    assert os.path.islink(f"{T}/_Review-Before-Trash/dead-link"), "symlink not moved as a link"
    assert os.path.isdir(f"{T}/Media/Photos")
    assert not os.path.exists(f"{T}/proj") and not os.path.exists(f"{T}/report.pdf")

    # -- Stage 7: verify passes, then catches a simulated loss -------------
    run(f"{S}/verify.py", "--work", W)
    v = json.load(open(f"{W}/verify.json"))
    assert v["missing"] == 0, v

    os.remove(f"{T}/_Review-Before-Trash/report copy.pdf")     # the test may delete; the executor may not
    r = run(f"{S}/verify.py", "--work", W, ok=False)
    assert r.returncode == 1 and json.load(open(f"{W}/verify.json"))["missing"] == 1, "verify missed a loss"

    # -- Rule: the executor's source contains no way to destroy anything ---
    #
    #     "Nothing is true, everything is permitted."
    #         -- William S. Burroughs
    #
    # Not here. In execute.py nothing is permitted except rename.
    src = open(f"{S}/execute.py").read()
    for forbidden in ("unlink(", "rmdir(", "rmtree(", "os.remove(", "shutil.move("):
        assert forbidden not in src, f"execute.py contains {forbidden}"

    shutil.rmtree(tmp)

    carriage_return_names()
    listed_but_unstatable()
    unstatable_at_verify()
    move_into_a_moved_folder()
    mapping_names_kept_exactly()
    print("ALL PASSED")


# ---------------------------------------------------------------------------
# Smaller fixtures, one rule each
# ---------------------------------------------------------------------------

def carriage_return_names():
    """A file name may contain a carriage return; the TSVs must not split on it.

    Finder marks a folder that has a custom icon with a file named "Icon\\r".
    The survey is told to hash nothing, so every row is matched the way an
    unreadable file on a network share is: by size and basename.
    """
    tmp = tempfile.mkdtemp(prefix="declutter-test-")
    T = os.path.join(tmp, "target")
    W = os.path.join(T, "_declutter")

    w(f"{T}/Icon\r", b"icon")
    w(f"{T}/mid\rname.txt", b"mid")                       # a lone \r is not a line ending either
    w(f"{T}/loose/Icon\r", b"moved!")                     # moved INTO the excluded tree below
    w(f"{T}/Library/app.db", b"app-managed")

    run(f"{S}/probe.py", T, "--work", W)
    run(f"{S}/survey.py", T, "--work", W, "--exclude", "Library", "--hash-max-mb", "0")

    # Stand in for the executor: one rename, logged the way it logs them.
    os.rename(f"{T}/loose/Icon\r", f"{T}/Library/Icon\r")
    with open(f"{W}/moves.tsv", "w") as f:
        f.write("source\tdestination\taction\ttime\n")
        f.write("loose/Icon\r\tLibrary/Icon\r\tmove\t2026-01-01T00:00:00\n")

    run(f"{S}/verify.py", "--work", W)
    v = json.load(open(f"{W}/verify.json"))
    assert v["before_files"] == 3 and v["missing"] == 0, v

    shutil.rmtree(tmp)


def listed_but_unstatable():
    """A file the walk lists but cannot stat is reported, never dropped in silence.

    A directory with read but no search permission lists its children and
    refuses lstat on them, which is what an SMB share does, some of the time,
    for a name its server cannot look up.
    """
    if os.geteuid() == 0:                                 # root can stat anything
        return

    tmp = tempfile.mkdtemp(prefix="declutter-test-")
    T = os.path.join(tmp, "target")
    W = os.path.join(T, "_declutter")

    w(f"{T}/plain.txt", b"plain")
    w(f"{T}/locked/inside.txt", b"inside")
    os.chmod(f"{T}/locked", 0o444)
    try:
        r = run(f"{S}/survey.py", T, "--work", W)
    finally:
        os.chmod(f"{T}/locked", 0o755)

    summary = json.load(open(f"{W}/summary.json"))
    assert summary.get("unstatable") == ["locked/inside.txt"], summary
    assert "WARN" in r.stderr and "unstatable" in r.stderr, r.stderr

    shutil.rmtree(tmp)


def unstatable_at_verify():
    """A file verify can list but not stat is still there: it counts by name alone.

    The survey could stat it, so it has a manifest row. Verify names it in
    the report. A file of another name that really is gone stays missing, and
    one unstatable file stands in for one manifest row, not for every row of
    that name.
    """
    if os.geteuid() == 0:                                 # root can stat anything
        return

    tmp = tempfile.mkdtemp(prefix="declutter-test-")
    T = os.path.join(tmp, "target")
    W = os.path.join(T, "_declutter")

    w(f"{T}/plain.txt", b"plain")
    w(f"{T}/locked/inside.txt", b"inside")
    w(f"{T}/other/inside.txt", b"same name, other bytes")

    run(f"{S}/probe.py", T, "--work", W)
    run(f"{S}/survey.py", T, "--work", W)

    os.chmod(f"{T}/locked", 0o444)
    try:
        r = run(f"{S}/verify.py", "--work", W)
        v = json.load(open(f"{W}/verify.json"))
        assert v["missing"] == 0 and v.get("unstatable") == ["locked/inside.txt"], v
        assert "WARN" in r.stderr and "unstatable" in r.stderr, r.stderr

        os.remove(f"{T}/plain.txt")                       # a real loss, under another name
        r = run(f"{S}/verify.py", "--work", W, ok=False)
        v = json.load(open(f"{W}/verify.json"))
        assert r.returncode == 1 and v["missing_sample"] == ["plain.txt"], v

        os.remove(f"{T}/other/inside.txt")                # a second loss, under the same name
        r = run(f"{S}/verify.py", "--work", W, ok=False)
        v = json.load(open(f"{W}/verify.json"))
        assert r.returncode == 1 and v["missing"] == 2, v
    finally:
        os.chmod(f"{T}/locked", 0o755)

    shutil.rmtree(tmp)


def move_into_a_moved_folder():
    """A file moved into a folder that was itself moved is counted once.

    Both destinations are inside an excluded tree, so verify walks both: the
    folder, and the file inside it. Counted twice, the file would stand in
    for its lost twin.
    """
    tmp = tempfile.mkdtemp(prefix="declutter-test-")
    T = os.path.join(tmp, "target")
    W = os.path.join(T, "_declutter")

    w(f"{T}/twin-a.bin", b"same bytes")
    w(f"{T}/twin-b.bin", b"same bytes")
    w(f"{T}/Folder/keep.txt", b"keep")
    w(f"{T}/Library/app.db", b"app-managed")

    run(f"{S}/probe.py", T, "--work", W)
    run(f"{S}/survey.py", T, "--work", W, "--exclude", "Library")

    # Stand in for the executor: the folder moves, then a file moves into it.
    os.rename(f"{T}/Folder", f"{T}/Library/Folder")
    os.rename(f"{T}/twin-a.bin", f"{T}/Library/Folder/twin-a.bin")
    with open(f"{W}/moves.tsv", "w") as f:
        f.write("source\tdestination\taction\ttime\n")
        f.write("Folder\tLibrary/Folder\tmove\t2026-01-01T00:00:00\n")
        f.write("twin-a.bin\tLibrary/Folder/twin-a.bin\tmove\t2026-01-01T00:00:01\n")

    run(f"{S}/verify.py", "--work", W)
    v = json.load(open(f"{W}/verify.json"))
    assert v["missing"] == 0 and v["hashed_after"] == 3, v

    os.remove(f"{T}/twin-b.bin")                           # the loss a double count would hide
    r = run(f"{S}/verify.py", "--work", W, ok=False)
    v = json.load(open(f"{W}/verify.json"))
    assert r.returncode == 1 and v["missing"] == 1, v

    shutil.rmtree(tmp)


def mapping_names_kept_exactly():
    """A mapping row can name a file whose name ends in a carriage return or a space.

    The executor takes the source exactly as written when that entry exists,
    and trims it only when it does not, so a padded name still finds its file.
    A mapping saved with CRLF line ends still reads.
    """
    tmp = tempfile.mkdtemp(prefix="declutter-test-")
    T = os.path.join(tmp, "target")
    W = os.path.join(T, "_declutter")

    w(f"{T}/Icon\r", b"")
    w(f"{T}/trail ", b"name ends in a space")
    w(f"{T}/trail", b"the same name without the space")
    w(f"{T}/padded.txt", b"padded in the mapping only")
    w(f"{T}/plain.txt", b"plain")

    run(f"{S}/probe.py", T, "--work", W)
    run(f"{S}/survey.py", T, "--work", W)

    with open(f"{W}/mapping.tsv", "w", newline="\n") as f:
        f.write("action\tsource\tdestination\treason\n")
        f.write("delete\tIcon\r\t\tfinder marker\n")
        f.write("move\ttrail \tKept\tname ends in a space\n")
        f.write("move\t padded.txt \tKept\tspaces the name does not have\n")

    r = run(f"{S}/execute.py", "--work", W)                # dry run
    assert "MISSING" not in r.stdout and "planned=3 errors=0" in r.stdout, r.stdout

    # The carriage return is shown as an escape, so the line stays one line
    # on a terminal and in the log.
    assert "DELETE Icon\\r -> _Review-Before-Trash/Icon\\r\n" in r.stdout, r.stdout
    assert b"\r" not in open(f"{W}/execute.log", "rb").read(), "raw carriage return in execute.log"

    run(f"{S}/execute.py", "--work", W, "--apply")
    for moved in ("_Review-Before-Trash/Icon\r", "Kept/trail ", "Kept/padded.txt"):
        assert os.path.lexists(f"{T}/{moved}"), f"{moved!r} did not land"
    assert os.path.lexists(f"{T}/trail"), "the row for 'trail ' took 'trail' instead"

    run(f"{S}/verify.py", "--work", W)
    v = json.load(open(f"{W}/verify.json"))
    assert v["before_files"] == 5 and v["missing"] == 0, v

    crlf = f"{W}/crlf.tsv"
    with open(crlf, "w", newline="\n") as f:
        f.write("action\tsource\tdestination\treason\r\n")
        f.write("keep\tplain.txt\t\tstays\r\n")
        f.write("\r\n")
    r = run(f"{S}/execute.py", "--work", W, "--mapping", crlf)
    assert "KEEP plain.txt" in r.stdout and "errors=0" in r.stdout, r.stdout

    shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
