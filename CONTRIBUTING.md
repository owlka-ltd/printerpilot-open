# Contributing

Changes are welcome. This project is shared as-is: a pull request may be answered slowly, or not at all, and you are free to keep
your own fork.

## Before you send a change

1. Run the tests for the part you changed (see [README.md](README.md#tests)) and add one that fails without your change.
2. Keep to one subject per pull request, and say what goes wrong without it.
3. Leave out private details: addresses, serial numbers, access codes, tokens, account names and photos of your home.
4. Only include files you may share. A model downloaded from a website usually is not yours to pass on.
5. A change that sends a printer a new command needs a test showing what happens while a print is running. Do not lower the 50 °C
   bed minimum.

Report security problems privately, as [SECURITY.md](SECURITY.md) explains.

## Sign your commits off

Every commit needs this line at the end of its message, with your own name and email address:

```
Signed-off-by: Your Name <you@example.com>
```

`git commit -s` adds it. The line means you agree to the [Developer Certificate of Origin 1.1](https://developercertificate.org/):
you wrote the change, or have the right to pass it on, and it may be shared under this project's licences. Each folder's licence is
listed in [docs/POLICY-LICENCES.md](docs/POLICY-LICENCES.md), and your change comes under the licence of the folder it is in. You
keep the copyright in your work.
