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
    print("ALL PASSED")


if __name__ == "__main__":
    main()
