# Design

## Source of truth
- Status: Active
- Last refreshed: 2026-09-15
- Primary product surfaces: ZCode dispatcher configuration page
- Evidence reviewed: `platforms/zcode/skill/mb-dispatch/assets/control.html`; CC-Switch provider presets, one-click switching, drag sorting, and minimal-intrusion guidance at https://github.com/Hortus-Edenensis/cc-switch

## Brand
- Personality: quiet, capable, developer-focused.
- Trust signals: current project, active mode, save target, and save result are always visible.
- Avoid: admin dashboards, dense forms, duplicate navigation, decorative metrics, and exposing storage schemas.

## Product goals
- Goals: select a mode in one click; understand model order at a glance; save with one primary action; make common models require no manual metadata.
- Non-goals: credential management, provider health monitoring, usage analytics, background patrol, or a general settings platform.
- Success signals: an existing preset can be selected and saved without typing; advanced provider fields stay out of the main flow.

## Personas and jobs
- Primary personas: one developer tuning dispatch behavior across several projects.
- User jobs: switch strategy, select preferred/fallback models, reuse a default, and override one project.
- Key contexts of use: brief desktop configuration before starting work.

## Information architecture
- Primary navigation: none; this is one focused page.
- Core routes/screens: project context, mode choice, current mode routing, collapsed model library.
- Content hierarchy: active mode first, routing second, model metadata last.

## Design principles
- One concept, one control: never represent mode or save scope with duplicate buttons.
- Presets before fields: recognizable models are one-click additions; custom metadata is progressive disclosure.
- Show the current decision, not the whole schema: group roles when a mode gives them the same route.
- Changes apply to new work only; in-flight work is never mutated.

## Visual language
- Color: neutral surfaces with one blue accent and restrained success/error colors.
- Typography: native system UI, strong hierarchy, compact supporting copy.
- Spacing/layout rhythm: 8px base, wide breathing room, maximum content width 1040px.
- Shape/radius/elevation: 10–16px radii, borders before shadows.
- Motion: short state transitions only.
- Imagery/iconography: simple text and familiar symbols; no decorative illustrations.

## Components
- Existing components to reuse: native buttons, selects, inputs, `details`, and HTML drag-and-drop.
- New/changed components: mode card, route chain, model preset, collapsible model row, toast.
- Variants and states: selected, disabled, dragging, expanded, saved, error.
- Token/component ownership: CSS variables in `control.html`; no separate design-system layer.

## Accessibility
- Target standard: practical WCAG 2.1 AA behavior.
- Keyboard/focus behavior: visible focus, buttons remain real buttons, Enter loads a project path.
- Contrast/readability: body text and controls meet normal-text contrast on light surfaces.
- Screen-reader semantics: headings, labels, buttons, and status live region.
- Reduced motion and sensory considerations: no required animation.

## Responsive behavior
- Supported breakpoints/devices: current desktop browsers; usable down to 680px.
- Layout adaptations: mode and route grids collapse to one column.
- Touch/hover differences: ordering is optimized for desktop drag; add/remove remains clickable.

## Interaction states
- Loading: short inline status.
- Empty: built-in defaults always provide usable models.
- Error: one concise toast; keep edits intact.
- Success: toast names the saved destination.
- Disabled: disabled models remain visible in the library and unavailable to new routing.
- Offline/slow network: all assets and configuration operations are local.

## Content voice
- Tone: short, direct Chinese labels.
- Terminology: 模式、主模型、备用模型、项目配置、用户默认.
- Microcopy rules: explain consequences, not implementation details.

## Implementation constraints
- Framework/styling system: Python standard library plus one self-contained HTML/CSS/JS asset.
- Design-token constraints: keep tokens local and minimal.
- Performance constraints: no framework, build step, remote asset, or background daemon.
- Compatibility constraints: Windows, macOS, and Linux browsers; ZCode/Codex storage remains isolated.
- Test/screenshot expectations: validate mode selection, grouped route mutation, preset addition, and save behavior with a local smoke.

## Open questions
- None for this iteration.
