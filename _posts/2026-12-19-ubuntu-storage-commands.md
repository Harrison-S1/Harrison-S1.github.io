---
layout: post
title: "How to diagnose ‘No space left on device’ on Ubuntu Server 26.10"
date: 2026-12-19 18:00:00 +0000
categories: [linux, ubuntu]
tags: [linux, ubuntu, storage]
render_with_liquid: false
---

A service tries to create a log file and reports `No space left on device`. You check `/` and there's plenty of room. Before you start clearing out old logs, check where the service was trying to write. If `/var/log` has its own filesystem, free space on `/` won't help.

These read-only checks are for [Ubuntu Server 26.10](https://releases.ubuntu.com/26.10). I'll use `/var/log` throughout. If your error names a different file, use the directory that should contain it, even if the file itself doesn't exist yet.

## Which filesystem holds the logs?

Give [findmnt](https://manpages.ubuntu.com/manpages/stonking/man8/findmnt.8.html) the directory with `-T`. Then run [df](https://manpages.ubuntu.com/manpages/stonking/man1/df.1.html) twice against the same path:

```bash
findmnt -T /var/log -o TARGET,FSTYPE
df -h /var/log
df -i /var/log
```

![Terminal output showing /var/log on the ext4 root filesystem, with 8.1G available and 1,558,062 free inodes](/assets/img/posts/ubuntu-storage-commands/space.png)

*Terminal capture of recorded output · Ubuntu 26.04.1 LTS. The device name is hidden. Both examples were run on this version, not on 26.10.*

Read `TARGET` first. Here it's `/`, so the logs share the root filesystem with other directories. If you see `/var` instead, anything else on that mount competes with the logs for space.

The `73%` under `Use%` applies to the whole filesystem. It tells you nothing about the size of `/var/log`. Look at `Avail` to see how much room is left for the write. In this case it's `8.1G`.

## Can the filesystem create another file?

The second `df` command counts inodes. An inode holds information about a file or directory. On a filesystem such as ext4, you can run out of inodes while you still have gigabytes free.

If `IFree` is zero, look for directories where a service creates lots of small files. Ranking directories by size alone could send you straight past the culprit. Here, only 24% of the inodes are in use. Neither reading shows an exhausted filesystem at the time of the check.

If your figures look like these, check the exact path in the service error again. A service might be failing to create a temporary file elsewhere. Run the same checks against that directory.

## Where has the space gone?

If `Avail` is low, use [du](https://manpages.ubuntu.com/manpages/stonking/man1/du.1.html) to estimate how much space the logs occupy. Pipe the result through [sort](https://manpages.ubuntu.com/manpages/stonking/man1/sort.1.html) to put the largest figures last.

```bash
du -xhd1 /var/log | sort -h
```

The `-x` option keeps the scan on one filesystem. `-d1` shows just the starting directory and its immediate subdirectories. It still reads deeper directories to calculate the totals, so a scan can take a while on a busy server. Both commands use `-h` so sizes such as `900M` and `2G` appear in the right order.

Here's the same check on a small example directory:

```bash
du -xhd1 demo | sort -h
```

![Sorted disk usage showing 6.5K for demo/small, 198K for demo/large and 205K for demo overall](/assets/img/posts/ubuntu-storage-commands/usage.png)

*Terminal capture of recorded output · Ubuntu 26.04.1 LTS. This separate example used a CIFS share, not the log directory.*

The `205K` line already includes both subdirectories and any files directly under `demo`. Adding the lines together would count the subdirectories twice. I'd look in `demo/large` next because it accounts for `198K` of the total.

Keep an eye out for `Permission denied`. In a test scan of `/var/log`, `du` couldn't read four directories, but `sort` still finished successfully. Treat those totals as incomplete.

If the logs account for very little and `findmnt` showed `/` as the full mount, widen the search:

```bash
du -xhd1 / | sort -h
```

If `/var` was the full mount, use `/var` instead. Starting at `/` with `-x` would skip the very filesystem you're trying to investigate.
