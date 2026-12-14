import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import shellparse  # noqa: E402


def argvs(command, cwd="/p"):
    return [c.argv for c in shellparse.commands(command, cwd) if c.argv]


class LexTests(unittest.TestCase):
    def test_separators(self):
        self.assertEqual(argvs("a 1; b 2 && c || d | e |& f & g\nh"),
                         [["a", "1"], ["b", "2"], ["c"], ["d"], ["e"], ["f"], ["g"], ["h"]])

    def test_quotes_are_removed_and_keep_operators_literal(self):
        self.assertEqual(argvs("git commit -m 'a; b && c' \"d | e\""), [["git", "commit", "-m", "a; b && c", "d | e"]])
        self.assertEqual(argvs("echo a\\ b"), [["echo", "a b"]])

    def test_substitution_and_subshell(self):
        self.assertIn(["git", "push"], argvs("echo $(git push)"))
        self.assertIn(["git", "push"], argvs("echo \"x $(git push) y\""))
        self.assertIn(["git", "push"], argvs("echo `git push`"))
        self.assertIn(["git", "push"], argvs("(cd x && git push)"))
        self.assertIn(["cat", ".env"], argvs("diff <(cat .env) other"))

    def test_wrappers_and_assignments(self):
        for cmd in ("A=1 B=2 git push", "env -i A=1 git push", "sudo -u root git push", "timeout -s KILL 30 git push",
                    "nohup nice -n 5 git push", "command git push", "xargs -n 1 git push", "env -S 'git push'",
                    "if git push; then echo ok; fi", "time git push"):
            self.assertIn(["git", "push"], argvs(cmd), cmd)

    def test_nested_shells(self):
        self.assertIn(["git", "push"], argvs("bash -c 'git push'"))
        self.assertIn(["git", "push"], argvs("bash -lc \"cd x && git push\""))
        self.assertIn(["git", "push"], argvs("eval git push"))
        self.assertIn(["git", "push"], argvs("sh <<EOF\ngit push\nEOF"))
        self.assertIn(["git", "push"], argvs("bash <<< 'git push'"))
        self.assertIn(["scripts/deploy.sh", "prod"], argvs("bash scripts/deploy.sh prod"))

    def test_heredoc_to_a_file_is_data_not_commands(self):
        got = argvs("cat > notes.md <<'EOF'\ngit push origin main\nEOF\necho done")
        self.assertEqual(got, [["cat"], ["echo", "done"]])

    def test_comments(self):
        self.assertEqual(argvs("ls # git push origin main"), [["ls"]])
        self.assertEqual(argvs("echo a#b"), [["echo", "a#b"]])

    def test_redirects(self):
        cmd = shellparse.commands("echo x >out.txt 2>&1 >>log <in", "/p")[0]
        self.assertEqual(cmd.argv, ["echo", "x"])
        self.assertEqual(cmd.redirects, [(">", "out.txt"), (">>", "log"), ("<", "in")])
        self.assertEqual(shellparse.commands("ls 2>/dev/null", "/p")[0].redirects, [(">", "/dev/null")])

    def test_cd_is_tracked(self):
        cmds = shellparse.commands("cd ui && rm -rf src; cd ../api; ls", "/p")
        self.assertEqual([(c.argv[0], c.cwd) for c in cmds], [("cd", "/p"), ("rm", "/p/ui"), ("cd", "/p/ui"), ("ls", "/p/api")])

    def test_unbalanced_input_does_not_raise(self):
        for cmd in ("echo 'unterminated", 'echo "x', "echo $(ls", "cat <<EOF\nno end", "a &&", "((", "", "\\"):
            shellparse.commands(cmd, "/p")


class ArgumentTests(unittest.TestCase):
    def test_git_parts(self):
        cmd = shellparse.commands("git -C sub -c a=b --no-pager push -u origin x", "/p")[0]
        self.assertEqual(shellparse.git_parts(cmd), ("push", ["-u", "origin", "x"], "/p/sub"))
        self.assertIsNone(shellparse.git_parts(shellparse.commands("gitk", "/p")[0]))

    def test_parse_args(self):
        longs, shorts, pos = shellparse.parse_args(["-fu", "--repo", "r", "--x=1", "a", "--", "-b"], ("--repo",))
        self.assertEqual((longs, shorts, pos), (["--repo", "--x"], "fu", ["a", "-b"]))
        _, shorts, pos = shellparse.parse_args(["-nm", "msg -n", "file"], (), "m")
        self.assertEqual((shorts, pos), ("nm", ["file"]))

    def test_write_targets(self):
        def targets(command):
            return shellparse.write_targets(shellparse.commands(command, "/p")[0])

        self.assertEqual(targets("rm -rf a b"), (["a", "b"], True))
        self.assertEqual(targets("cp -r a b dest"), (["dest"], False))
        self.assertEqual(targets("mv a b"), (["a", "b"], True))
        self.assertEqual(targets("sed -i '' 's/a/b/' f.py"), (["f.py"], False))
        self.assertEqual(targets("sed -i -e s/a/b/ f.py g.py"), (["f.py", "g.py"], False))
        self.assertEqual(targets("sed -n 1,5p f.py"), ([], False))
        self.assertEqual(targets("echo x > f"), (["f"], False))
        self.assertEqual(targets("dd if=a of=b"), (["b"], False))
        self.assertEqual(targets("git checkout main -- a b"), (["a", "b"], False))
        self.assertEqual(targets("git checkout main"), ([], False))
        self.assertEqual(targets("cat a b"), ([], False))


if __name__ == "__main__":
    unittest.main()
