# Attention Queue: no-window UI checks

From the prototype folder:

```sh
sh qa/native-check.sh && node --experimental-vm-modules qa/behavior.mjs
```

Both accept the path to the mod folder as an optional final argument. Tested with the installed macOS Herdr and Node 24; no package installation.

* **Native description check.** The first pass checks unmodified copies of the JS/manifest with the real `Herdr check` binary. The second wraps only the temporary copy to exercise the narrow branch, date editor and a held-delivery history row. The check runs with a blank environment, private temporary homes, no user-home reads (except the application bundle), no network, no forking and no writes outside its temporary directory. Its warning about launchd submission being refused is expected: the check falls back to the restricted process. Neither pass opens a pane or runs the delivery helper.
* **Pane behavior.** Node evaluates the staged mod in a VM with recording element builders and a memory-only Herdr API; `exec` returns synthetic JSON and captures arguments rather than starting anything. The test calls the pane's actual handlers and asserts tree content, recipient/draft separation, actionable vs. unverified asks, routing outcome wording, filters, scheduling, failed reads and recovery. Polling and resize events are simulated, not measured. This suite checks the UI/helper boundary; it isn't a backend delivery test.
* **No visual signoff.** The installed CLI's `check` does not lay out elements. Its `shot` captures the existing window, not a standalone mod. Neither these checks nor the older roster harness can establish readability, clipping, hit targets, native keyboard behavior or focus in an actual pane. Opening the prototype from the palette and looking at a narrow split remain manual checks for whoever tries it first.
