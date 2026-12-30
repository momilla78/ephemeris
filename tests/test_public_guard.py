"""Public-copy guard (scripts/check-public.sh, scripts/public_guard), against real
throwaway git repositories.

Fake values are assembled at run time, so neither the level 1 scanners nor the
public-copy check of this very repository see a literal that looks like a
credential, an address or a home path in this file.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(ROOT, "scripts", "public_guard")
CHECK = os.path.join(ROOT, "scripts", "check-public.sh")
NOREPLY = "1+someone@users.noreply.github.com"
ACCOUNT = "98765" + "4321098"          # 12 digits, not a placeholder
PERSON = "Zebedeo"                     # stands for a name in the denylist
MAIL = "real.person" + "@" + "mail-provider.test"
HOME = "/" + "Users" + "/zebedeo/x"


class Repo:
    def __init__(self, path, email=NOREPLY, name="someone"):
        self.path, self.email, self.name = path, email, name
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME=self.name, GIT_AUTHOR_EMAIL=self.email,
                   GIT_COMMITTER_NAME=self.name, GIT_COMMITTER_EMAIL=self.email)
        return subprocess.run(["git", "-C", self.path, *args], check=True,
                              capture_output=True, text=True, env=env).stdout

    def commit(self, files, message="change"):
        for rel, text in files.items():
            full = os.path.join(self.path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            if text is None:
                os.remove(full)
            else:
                with open(full, "w", encoding="utf-8", errors="surrogateescape") as fh:
                    fh.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def check(self, denylist=None, verbose=False, *revs):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PUBLIC_DENYLIST", "PUBLIC_DENYLIST_FILE", "PUBLIC_CHECK_VERBOSE")}
        if denylist is not None:
            env["PUBLIC_DENYLIST"] = denylist
        if verbose:
            env["PUBLIC_CHECK_VERBOSE"] = "1"
        out = subprocess.run([CHECK, *revs], cwd=self.path, capture_output=True, text=True, env=env)
        return out.returncode, out.stdout + out.stderr


class TestCheckPublic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_repository_passes(self):
        self.repo.commit({"README.md": "Demo account 111122223333, mail ops@example.com\n"})
        code, out = self.repo.check()
        self.assertEqual(code, 0, out)
        self.assertIn("clean", out)

    def test_hits_are_reported_without_the_matched_text(self):
        self.repo.commit({"infra/main.tf": 'account = "{}"\n'.format(ACCOUNT),
                          "docs/a.md": "write to {}\nfrom {}\n".format(MAIL, HOME)})
        code, out = self.repo.check()
        self.assertEqual(code, 1)
        for part in ("infra/main.tf:1\taws-account-id", "docs/a.md:1\temail", "docs/a.md:2\thome-path"):
            self.assertIn(part, out)
        for secret in (ACCOUNT, "real.person", "zebedeo"):
            self.assertNotIn(secret, out)

    def test_digits_inside_a_hex_digest_are_not_an_account(self):
        digest = "ab" + ACCOUNT + "c" * 50                      # 64 hex chars, 12 digits inside
        self.repo.commit({"requirements.txt": "x==1 \\\n    --hash=sha256:{}\n".format(digest),
                          "sha.txt": "commit {}\n".format("f" * 4 + ACCOUNT + "e" * 24)})
        code, out = self.repo.check()
        self.assertEqual(code, 0, out)

    def test_account_ids_in_every_position_are_found(self):
        other = "12345" + "6789012"
        lines = [ACCOUNT, '"{}"'.format(ACCOUNT), "account={}".format(ACCOUNT),
                 "arn:aws:iam::{}:role/x".format(ACCOUNT), "{},{}".format(ACCOUNT, other),
                 "acct{}".format(ACCOUNT)]
        self.repo.commit({"ids.txt": "\n".join(lines) + "\n"})
        code, out = self.repo.check()
        self.assertEqual(code, 1)
        for num in range(1, 7):
            self.assertIn("ids.txt:{}\taws-account-id".format(num), out)
        self.assertNotIn(other, out)

    def test_two_adjacent_accounts_are_both_found(self):
        # A boundary character consumed by the first match would hide the real id after it.
        self.repo.commit({"b.txt": "111122223333,{}\n".format(ACCOUNT)})
        code, out = self.repo.check()
        self.assertEqual(code, 1, out)
        self.assertIn("b.txt:1\taws-account-id", out)

    def test_value_removed_later_is_still_found_in_history(self):
        self.repo.commit({"a.txt": ACCOUNT + "\n"})
        self.repo.commit({"a.txt": "gone\n"})
        code, out = self.repo.check()
        self.assertEqual(code, 1)
        self.assertIn("a.txt:1\taws-account-id", out)

    def test_credentials(self):
        key_id = "AK" + "IA" + "Q" * 16
        pem = "-----BEGIN " + "RSA PRIVATE KEY-----"
        age = "AGE-SECRET" + "-KEY-1" + "Q" * 20
        hook = "https://hooks.slack.com/services/" + "T0123456/B0/xyz"
        self.repo.commit({"k.txt": "\n".join([key_id, pem, age, hook]) + "\n",
                          "check.sh": 'grep -q -- "{}" f\n'.format(pem)})
        code, out = self.repo.check()
        self.assertEqual(code, 1)
        for part in ("k.txt:1\taws-access-key", "k.txt:2\tprivate-key",
                     "k.txt:3\tprivate-key", "k.txt:4\tslack-webhook"):
            self.assertIn(part, out)
        self.assertNotIn("check.sh", out)   # a script looking for a PEM header holds no key

    def test_tokens_hosts_and_linux_homes(self):
        classic = "gh" + "p_" + "Q" * 36
        fine = "github" + "_pat_" + "Q" * 50
        slack = "xo" + "xb-" + "1234567890-abcdef"
        host = "d1a2b3c4d5e6f7" + ".cloudfront.net"
        self.repo.commit({"t.txt": "\n".join([classic, fine, slack, host,
                                               "cd /home/" + PERSON.lower()]) + "\n"})
        code, out = self.repo.check()
        self.assertEqual(code, 1)
        for part in ("t.txt:1\tgithub-token", "t.txt:2\tgithub-token", "t.txt:3\tslack-token",
                     "t.txt:4\tcloudfront-host", "t.txt:5\tlinux-home"):
            self.assertIn(part, out)
        self.assertNotIn(classic, out)

    def test_placeholder_tokens_hosts_and_homes_pass(self):
        self.repo.commit({"p.md": "\n".join([
            "token: gh" + "o_short", "x.cloudfront.net", "cd /home/runner/work",
            "https://console.example.com/home/dashboard", "xo" + "xb-..."]) + "\n"})
        code, out = self.repo.check()
        self.assertEqual(code, 0, out)

    def test_author_name_in_denylist_is_refused(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Repo(tmp.name, name=PERSON + " Rossi")
        repo.commit({"a.md": "x\n"})
        code, out = repo.check(PERSON)
        self.assertEqual(code, 1)
        self.assertIn("author-or-committer-name", out)
        self.assertNotIn(PERSON, out)
        self.assertEqual(repo.check()[0], 0)   # without a denylist: nothing to compare

    def test_public_handle_passes_even_if_denied(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Repo(tmp.name, name="momillalab")
        repo.commit({"a.md": "x\n"})
        # A public handle in the denylist must not break history already published.
        code, out = repo.check("momillalab\n" + PERSON)
        self.assertEqual(code, 0, out)

    @unittest.skipUnless(os.path.exists(os.environ.get(
        "EPHEMERIS_DENYLIST_BASE", os.path.expanduser("~/.config/ephemeris/denylist.txt"))),
        "needs the personal denylist base file")
    def test_guard_files_pass_their_own_check(self):
        # Every public copy commits these files: they must never hold a denied term.
        denylist = subprocess.run([sys.executable, os.path.join(GUARD, "denylist.py")],
                                  capture_output=True, text=True, check=True).stdout
        files = {}
        for name, path in (("check-public.sh", CHECK),
                           ("public-check.yml", os.path.join(GUARD, "public-check.yml"))):
            with open(path) as fh:
                files["scripts/" + name] = fh.read()
        self.repo.commit(files)
        code, out = self.repo.check(denylist)
        self.assertEqual(code, 0, out)

    def test_denylist_in_contents_file_names_and_messages(self):
        self.repo.commit({"notes/{}.md".format(PERSON.lower()): "hello\n",
                          "b.md": "written by {}\n".format(PERSON.upper())}, "thanks " + PERSON)
        code, out = self.repo.check("# comment\n\n" + PERSON)
        self.assertEqual(code, 1)
        self.assertIn("b.md:1\tdenylist", out)
        self.assertIn("denylist-in-file-name", out)
        self.assertIn("(commit message)\tdenylist", out)
        self.assertNotIn(PERSON.lower(), out.lower())   # CI log: the path is withheld
        code, out = self.repo.check(PERSON, True)
        self.assertIn("notes/{}.md".format(PERSON.lower()), out)   # the local hook shows it

    def test_denylist_matches_whole_words_only(self):
        self.repo.commit({"a.md": "{}ville\n".format(PERSON)})
        self.assertEqual(self.repo.check(PERSON)[0], 0)

    def test_denylist_term_next_to_an_underscore_and_in_a_binary_file(self):
        self.repo.commit({"a.txt": "{}_home\n".format(PERSON), "b.bin": "\0{}\0\n".format(PERSON)})
        code, out = self.repo.check(PERSON)
        self.assertEqual((code, "a.txt:1" in out, "b.bin:1" in out), (1, True, True), out)
        self.repo.commit({"a.txt": None, "b.bin": None, "c.txt": "MY_APP_ROLE\n"})
        self.assertEqual(self.repo.check("My_App", False, "HEAD~1..HEAD")[0], 0)

    def test_compiled_file_with_bytes_that_are_not_utf8(self):
        home = "/Users/" + PERSON.lower()
        self.repo.commit({"b.bin": "\udcff\0\udce3{}\udcff\0\n".format(home)})
        with mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8", "LANG": "en_US.UTF-8"}):
            code, out = self.repo.check(PERSON)
        self.assertEqual((code, "denylist" in out, "home-path" in out), (1, True, True), out)
        self.assertNotIn(PERSON.lower(), out)

    def test_accented_term_in_another_case(self):
        self.repo.commit({"b.txt": "SOCIET\u00c0 X\n"})
        self.assertEqual(self.repo.check("Societ\u00e0")[0], 1)

    def test_personal_commit_address_is_refused(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Repo(tmp.name, email=MAIL)
        repo.commit({"a.md": "x\n"})
        code, out = repo.check()
        self.assertEqual(code, 1)
        self.assertIn("author-or-committer-email", out)
        self.assertNotIn("real.person", out)

    def test_dependabot_sign_off_passes_but_not_a_personal_one(self):
        bot = "Signed-off-by: dependabot[bot] <support@" + "github.com>"
        self.repo.commit({"a.md": "x\n"}, message="Bump x\n\n" + bot)
        self.assertEqual(self.repo.check()[0], 0)
        for line in ("Signed-off-by: dependabot[bot] <{}>".format(MAIL),
                     bot + " and " + MAIL,
                     "Signed-off-by: Someone <support@" + "github.com>"):
            self.repo.commit({"a.md": line + "\n"}, message="Bump y\n\n" + line)
            code, out = self.repo.check(None, False, "HEAD^!")
            self.assertEqual(code, 1, line)
            self.assertIn("(commit message)\temail", out)

    def test_public_allow_lists_placeholders(self):
        self.repo.commit({"a.md": ACCOUNT + "\n", ".public-allow": "# demo id\n" + ACCOUNT + "\n"})
        self.assertEqual(self.repo.check()[0], 0)

    def test_range_checks_only_the_given_commits(self):
        self.repo.commit({"a.txt": ACCOUNT + "\n"})
        first = self.repo.git("rev-parse", "HEAD").strip()
        self.repo.commit({"a.txt": None})   # each checked commit is checked with its whole tree
        self.assertEqual(self.repo.check(None, False, first + "..HEAD")[0], 0)
        self.assertEqual(self.repo.check()[0], 1)


class TestDenylist(unittest.TestCase):
    def test_registry_terms_skip_public_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = os.path.join(tmp, "registry")
            os.makedirs(registry)
            base = os.path.join(tmp, "base.txt")
            with open(base, "w") as fh:
                fh.write("# names\n{}\nab\n".format(PERSON))
            with open(os.path.join(registry, "private.yaml"), "w") as fh:
                fh.write("name: Secret_Thing\nrepo: someone/secret_thing\n"
                         "notes: see https://app.zebedeo.dev and example.com\n"
                         "cloud:\n  aws_accounts:\n    - id: '{}'\n      region: eu-central-1\n"
                         "  gcp_projects: [zeb-project-1]\n".format(ACCOUNT))
            with open(os.path.join(registry, "copy.yaml"), "w") as fh:
                fh.write("name: Kite\nrepo: someone/kite\npublic_copy_of: Secret_Thing\n")
            with open(os.path.join(registry, "_template.yaml"), "w") as fh:
                fh.write("name: Template_Name\n")
            out = subprocess.run([sys.executable, os.path.join(GUARD, "denylist.py"), "--base", base,
                                  "--registry", registry],
                                 capture_output=True, text=True, check=True).stdout.split()
        # The repo name repeats the project name, so it is counted once.
        self.assertEqual(len(out), 5, out)
        for term in (PERSON, "Secret_Thing", ACCOUNT, "app.zebedeo.dev", "zeb-project-1"):
            self.assertIn(term, out)
        for term in ("Kite", "kite", "ab", "example.com", "Template_Name"):
            self.assertNotIn(term, out)


if __name__ == "__main__":
    unittest.main()
