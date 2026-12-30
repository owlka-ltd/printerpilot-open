# Security

## Reporting a problem

Please do not open a public issue for a security problem. Use GitHub's private route: the repository's **Security** tab, then
**Report a vulnerability**. Say what you did, what happened and which version or commit you used. Please leave out real tokens,
printer serial numbers and access codes.

This project is shared as-is, with no promised support, so there is no promised reply time and no bounty.

## What PrinterPilot protects against

- A phone or computer needs a token before the hub answers it. The relay carries sealed messages it cannot read.
- Printer commands pass a list of what is allowed in the printer's current state.
- Code written by the AI for a design runs in a sandbox. Steps taken by the chat pass a safety check first.

**The command list and the chat's safety check guard against accidents, not attackers.** They catch an AI's honest mistakes. They are
not a barrier against a deliberately hostile AI, against text written to trick it (a web page or file the chat reads), or against a
person who already has a token. The check's rules are published in `hub/gate/vendor/`, so assume they are known. A way round the check
that needs deliberate effort is not a security problem here; an ordinary step it lets through by mistake is worth reporting.

A chat step that needs a person's yes is refused when the Owlka app is not installed on the hub's computer. It is never run unasked.

## What you should know before running it

- **The hub speaks plain HTTP and listens on every network interface.** Anyone who can watch your home network can read its traffic,
  tokens included. Run it only on a network you trust, never forward its port to the internet, and use a relay for access from
  outside. `--host 127.0.0.1` limits it to the one computer.
- **A new hub belongs to the first account that claims it from the same network in its first two hours.** Claim it straight after
  installing. After that, `python -m printerpilot_hub allow-claim` on the hub's computer opens it for another two hours.
- **A token is powerful.** It can control printers, read files in the hub user's home folder that the file browser allows, and use
  the chat, which can run commands on the hub's computer. Remove a lost phone's token.
- **Bambu printers use a certificate nobody has signed, so the hub cannot prove it is genuine.** It remembers the first one each printer
  shows and puts a note on the printer if that changes, but it does not refuse the connection. Another device on your network could
  pretend to be the printer and learn its access code.
- **Klipper printers usually have no password at all.** That is how they ship. Keep them off networks you do not trust.
