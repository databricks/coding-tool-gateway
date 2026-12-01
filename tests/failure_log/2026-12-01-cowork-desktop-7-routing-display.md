- date: 2026-12-01
- test: Cowork Desktop 7 routing display
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

resolves the unconfirmed Desktop 7.37095.0 / agent 2.1.331 display cause. Desktop draws only recorded messages, so SDK `ui_log` notices and hook-streamed thinking never render, and plugin-added text blocks are recorded after the calls. Under server review the stream extension now changes only the Agent `description`; a manual Apple Silicon run showed model and reason in the agent header and the relabelled call ran. Unlabelled calls add the CLI launch receipt.
