---
layout: post
title: "Controlled publishing check: safe recovery"
date: 2026-12-12 08:00:00 +0000
categories: [engineering]
tags: [automation, validation]
description: "A labelled controlled validator rejection and recovery fixture."
render_with_liquid: false
---

## Controlled recovery test

This intentionally labelled engineering fixture verifies that a benign unsupported formatting element stops routine publication. Marker: LIVE-CONTENT-436-RECOVERY. It is not an operations guide and does not contact any service.

The initial benign raw HTML was rejected. This corrected version uses ordinary safe Markdown without weakening the validator.

## Bounded example

Inline code `total = 6 * 7` and this passive arithmetic example remain ordinary technical content.

```python
total = 6 * 7
assert total == 42
```
