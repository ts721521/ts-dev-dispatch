# ZCode isolated offline implementation plan

Authorization date: 2026-09-13  
Authorization task: `01a09aea-64b5-7fc2-96bd-6951784a5a95`

## Gates and stop condition

Issue 001 loading and attribution evidence remains `pending`. The offline-development gate is authorized for issues 002–009 in isolated repository candidate and synthetic-rehearsal roots from immutable, hash-pinned observed inputs. The plan stops before release acceptance, promotion, installation, live deployment, or 009 live execution. Actual ZCode loading, independently verified ZCode-only deployment destinations, and required macOS real-machine behavior remain mandatory for those later stages.

## Execution order

```text
001 evidence pending; offline gate authorized
  ├─> 002 packaging/discovery ─┐
  └─> 004 site/capabilities ───┴─> 005 SQLite state
                                      ├─> 003 read-only activation ─┐
                                      └─> 006 model routing ────────┴─> 007 candidates
                                                                            └─> 008 offline integration
                                                                                  └─> 009 proposal only
```

Use Codex native agents for bounded implementation and independent review. The maintenance-owner session performs review, acceptance, and merge. Legacy spawn, patrol, bootstrap, deployment, and live ZCode task paths remain disabled.

## Non-goals

This plan does not modify Codex, ModelBridge, shared live files, or any live ZCode installation, configuration, task, session, process, or state. It does not change remote issue, milestone, release, or promotion state.
