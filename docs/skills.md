# Skills

A skill is a page of instructions that an agent opens when a request fits it. cheeseless brings four, for
the agent you talk to. Once they are installed, "build this with cheeseless" is enough: the agent checks the
machine, reads `cheeseless guide` and starts asking about your spec.

- [`cheeseless`][1] notices that a job is one for cheeseless, says so if it is not, and hands over to the
  guide.
- [`cheeseless-contract`][2] turns a wish into `spec.md` and `criteria.yaml`. It knows how to make a library,
  a service, a bug fix or a refactoring testable, and has two complete examples.
- [`cheeseless-review`][3] goes through the finished branch with you, looks for code that was written for the
  tests, and helps with the merge and with CI.
- [`cheeseless-setup`][4] installs cheeseless, gets logins, engines and MCP to work, and knows how your tools
  get into the boxes.

[1]: https://github.com/kamilrybacki/cheeseless/blob/main/src/cheeseless/skills/cheeseless/SKILL.md
[2]: https://github.com/kamilrybacki/cheeseless/blob/main/src/cheeseless/skills/cheeseless-contract/SKILL.md
[3]: https://github.com/kamilrybacki/cheeseless/blob/main/src/cheeseless/skills/cheeseless-review/SKILL.md
[4]: https://github.com/kamilrybacki/cheeseless/blob/main/src/cheeseless/skills/cheeseless-setup/SKILL.md

What an operator does step by step is in none of them. That is in the [guide](guide.md) and in the replies,
which always belong to the version you have installed.

## Install

```sh
cheeseless skills install
```

This copies them for the agents it finds on your PATH: to `~/.claude/skills` for Claude Code and to
`~/.agents/skills` for Codex. Gemini CLI and OpenCode look into the second directory as well. With
`--for claude`, `--for codex` or `--for DIRECTORY` you choose yourself.

In Claude Code, `/cheeseless` starts the first skill, and Claude opens any of them by itself when your
request fits its description.

In Codex, type `$cheeseless` or say the name. Codex shows its model only what the skills are called, not what
they are for, unless you put `omit_skill_descriptions = false` under `[features]` in `~/.codex/config.toml`.
It also needs the MCP server. The sandbox around its shell does not let cheeseless start its own boxes, and MCP
servers run outside of it:

```sh
codex mcp add cheeseless -- cheeseless mcp
```

## Update and remove

After an update of cheeseless, run `cheeseless skills install` again. `cheeseless doctor` reminds you if you
forget. `cheeseless skills` shows which copies you have and whether they are from this version, and
`cheeseless skills remove` takes them away.

You can change a copy. From then on it is yours: an update keeps the whole skill as it is and says so, and
`--force` replaces it. Files that you add to a skill's directory are never touched.

They are copies because a link would break as soon as cheeseless is installed with another Python. If you keep
your skills in a repository of your own and link to them, those links are left alone.

## For a team

`cheeseless skills install --for .claude/skills`, or `--for .agents/skills` for Codex, puts them into the
project. Commit them, and everybody who works on it has them. The test writer and the coder see the project,
so they get them as well, and the first skill sends them back to their own job. In your home directory only
your own agent finds them.

## As a plugin

The repository is also a plugin marketplace that Claude Code and Codex can read. The plugin has the same four
skills and starts the MCP server. It does not contain cheeseless, but the setup skill can install that.

```sh
claude plugin install cheeseless --marketplace kamilrybacki/cheeseless
```

```sh
codex plugin marketplace add kamilrybacki/cheeseless
codex plugin add cheeseless@cheeseless
```

Its skills carry the plugin's name in front, so the first one is `/cheeseless:cheeseless`. Updates come with
`claude plugin update cheeseless@cheeseless` and `codex plugin marketplace upgrade`.

Take the plugin or the copies. With both, your agent has every skill twice.
