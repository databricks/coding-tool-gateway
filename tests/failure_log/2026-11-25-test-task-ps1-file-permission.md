- date: 2026-11-25
- test: `scripts/cowork-inference/test-task.ps1` file permission
- kind: test bug
- PR: #1830

run 45512696751: inference teardown at 23:49:52 killed ongoing VM download; restarted decompression at 23:50:02 delayed the folder permission until 23:50:45, past its 20 s wait. Inference now waits for VM startup before teardown within its existing deadline. In job 139069286913 (artifact 15004347695), the picker selected `runneradmin` before confirming navigation to `CoworkProbe`; job 139098507010 (artifact 15007652578) similarly stayed at `runneradmin` without a permission dialog. A first fix then failed jobs 139120854618, 139120854466 and 139120854378 because Ctrl+L focused a breadcrumb exposed as a Pane, not an address Edit; the path was never sent. The native field fix verified the exact path and selected the folder in jobs 139139499689 and 139139499767 (artifacts 15012403968 and 15014055238), but the following UI snapshot cast a null handle and failed. Snapshots now tolerate absent handles; the exact folder-permission assertion and existing 20-second budget remain. Windows jobs 139150199273 and 139150199259 passed end-to-end.
