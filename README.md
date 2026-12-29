# The Claude Office

A cozy pixel office where each little Claude is one of your running Claude Code sessions.

![A Claude gets thrown across the office, then a tower of them topples](docs/demo.gif)

## Run it

You need Python 3 and [Claude Code](https://claude.com/claude-code). Nothing to install.

```bash
git clone https://github.com/niluo-shiqi/claude-office.git
cd claude-office
python3 office.py
```

Open http://localhost:4747. To look around without any sessions, try http://localhost:4747/?demo=1.

Port taken? Add `--port 5000`.

## Who's doing what

| Where they are | What it means |
| --- | --- |
| Desk | Writing or thinking |
| Bookshelves | Reading and searching files |
| Workbench | Running commands |
| Telescope | Browsing the web |
| Front door | Has a question for you |
| Beanbag | Resting |
| Green flag | Just finished |

Small Claudes are subagents. Click anyone for details, and the bell turns on alerts.

## Play

- **Drag and flick** to throw, let go gently to put down
- **Rub** to pet, **click four times fast** to annoy
- **Stack** them into towers
- **Throw the ball** for resting Claudes, or **dangle the yarn** for the cat

It's all pretend. Your sessions never notice.

## Usage limits

To see your 5-hour and weekly limits, add the small plugin in `mod/`:

- **Desktop app:** + next to the message box, Plugins, Add marketplace, `niluo-shiqi/claude-office`, then add `office-limits`
- **Terminal:** `/plugin install office-limits --marketplace niluo-shiqi/claude-office`

It saves two percentages and their reset times to `~/.claude/office-limits.json`, and nothing else. The bars appear after your next message.

## Privacy

It only reads your local Claude Code logs, and only answers to your own computer. Nothing is uploaded. The page does show session names, file names and short step descriptions, so check before you share a screenshot, or use the demo.

## Good to know

- It reads Claude Code's own log files, which aren't an official format, so an update could break it.
- Built and tested on Linux. macOS and Windows should work but are untested.
- The GPU meter shows up if you have an NVIDIA card.
- A Claude waiting for a permission prompt still looks busy.

Tests: `python3 test_office.py`

MIT license. An unofficial fan project, not affiliated with Anthropic.
