My dotfiles for macOS and Linux.

## Usage

Ensure that git is installed, then:

    git clone https://github.com/weakish/dotfiles
    cd dotfiles
    cp myconfig.example.py myconfig.py
    # edit myconfig.py
    sh script/setup

`script/setup` detects the platform:

- **macOS**: installs packages with MacPorts/Homebrew and applies the full desktop config.
- **Codex Cloud** (Linux with `CODEX_ENVIRONMENT_ID` set) uses the bundled `uv` and Python to run `doit` in an isolated environment. It skips apt, toolchain upgrades, and agent installers. Run with a writable home directory outside the workspace sandbox. The first run needs access to PyPI. As on other Linux hosts, setup overwrites `~/.vimrc` and the Herdr config, replaces `~/.agents/skills`, and links the skills into Gemini.
- **Other Linux** (Debian/Ubuntu): installs `linux-packages.txt` with apt and applies the minimal headless dev VM config.

Linux keeps git at its defaults (no `.gitconfig`) and skips the macOS-only pieces: kitty, Hammerspoon/PaperWM, and `.zprofile`. It also skips `.hgrc` and `.zshrc`, because setup installs neither mercurial nor zsh on Linux.

Outside Codex Cloud, Linux installs [mise](https://mise.jdx.dev) from its apt repository, enabled with `extrepo` (Debian's catalog of third-party repositories). On macOS, setup installs the MacPorts `mise` port.

Outside Codex Cloud, Linux also installs coding agents into `~/.local/bin`: [Pi](https://pi.dev) on the mise Node.js 22, [Codex CLI](https://github.com/openai/codex), [Hermes Agent](https://github.com/NousResearch/hermes-agent), [Claude Code](https://code.claude.com/docs/en/quickstart), [Antigravity CLI](https://antigravity.google/docs/getting-started/) (`agy`), and [Grok Build](https://docs.x.ai/build/overview) (`grok`, also linked as `agent`). Setup installs them without the interactive steps, so run each one once to sign in or configure a model. A later run upgrades Pi, Codex, Antigravity, and Grok Build when a newer release is available. Pi also gets the [pi-web-access](https://github.com/nicobailon/pi-web-access) package for keyless web search and page fetching; other providers' keys go in `~/.pi/agent/web-search.json`. On macOS, setup installs the MacPorts `codex` and `claude-code` ports, the Homebrew `antigravity-cli` cask when Homebrew is present, and otherwise the official `agy` installer into `~/.local/bin`.

Edit `linux-packages.txt` to add or remove apt packages.

## Features

- Vim in private mode.

- [Sign all git commits and tags][git-sign] with ssh key (macOS only).

    Git supports signing commits with a GPG, SSH, or X.509 key.
    I prefer the SSH key for signing because I mainly use ssh protocol to communite with git server, thus the ssh key is always available on the machine.

    Please edit `.config/git/allowed_signers` to add your trusted ssh public keys.

[git-sign]: https://blog.gitbutler.com/signing-commits-in-git-explained/

For details, refer to the configuration files and scripts in this repository.

## Known Issues

- It OVERWRITES changes you made to your configuration files.
- Too many git aliases.

## Notes

`ports.txt` is generated via `port installed requested and active`.
`myports.txt`, `requested.txt`, and `restore_ports.tcl` are used for MacPorts [migration].

Pull requests are welcome.

[migration]: https://trac.macports.org/wiki/Migration
