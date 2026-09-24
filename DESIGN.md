# Design

## Source of truth
- Status: Active
- Last refreshed: 2026-09-24
- Primary product surfaces: isolated ZCode and Codex dispatcher configuration pages
- Evidence reviewed: `platforms/zcode/skill/mb-dispatch/assets/control.html`; CC-Switch provider presets, one-click switching, drag sorting, and minimal-intrusion guidance at https://github.com/Hortus-Edenensis/cc-switch

## Brand
- Personality: quiet, capable, developer-focused.
- Trust signals: current project, active mode, save target, and save result are always visible.
- Avoid: admin dashboards, dense forms, duplicate navigation, decorative metrics, and exposing storage schemas.

## Product goals
- Goals: select a mode in one click; understand enabled-model priority at a glance; save with one primary action; make common models require no manual metadata.
- Non-goals: credential management, provider health monitoring, usage analytics, background patrol, or a general settings platform.
- Success signals: an existing preset can be selected and saved without typing; advanced provider fields stay out of the main flow.

## Personas and jobs
- Primary personas: one developer tuning dispatch behavior across several projects.
- User jobs: switch strategy, adjust roles/models, reuse recommendations, and save personal schemes. Codex model settings are global, not project overrides.
- Key contexts of use: brief desktop configuration before starting work.

## Information architecture
- Primary navigation: none; this is one focused page.
- Core routes/screens: project context, mode choice, current mode routing, collapsed model library.
- Content hierarchy: active mode first, routing second, model metadata last.

## Design principles
- One concept, one control: never represent mode or save scope with duplicate buttons.
- Presets before fields: recognizable models are one-click additions; custom metadata is progressive disclosure.
- Show the current decision, not the whole schema: group roles when a mode gives them the same route.
- Preserve meaningful differences: split a grouped route into role cards when loaded role sequences differ.
- Changes apply to new work only; in-flight work is never mutated.
- Model order is priority, not automatic retry: launch selects only the first enabled model resolved for the role.

## Visual language
- Color: neutral surfaces with one blue accent and restrained success/error colors.
- Typography: native system UI, strong hierarchy, compact supporting copy.
- Spacing/layout rhythm: 8px base, wide breathing room, maximum content width 1040px.
- Shape/radius/elevation: 10–16px radii, borders before shadows.
- Motion: short state transitions only.
- Imagery/iconography: simple text and familiar symbols; no decorative illustrations.

## Components
- Existing components to reuse: native buttons, selects, inputs, `details`, and HTML drag-and-drop.
- New/changed components: mode card, route chain, single-model selector, model preset, collapsible model row, toast.
- Variants and states: selected, disabled, dragging, expanded, unsaved, saved, error.
- Token/component ownership: CSS variables in `control.html`; no separate design-system layer.

## Accessibility
- Target standard: practical WCAG 2.1 AA behavior.
- Keyboard/focus behavior: visible focus, buttons remain real buttons, Enter loads a project path, and arrow keys reorder focused model chips.
- Contrast/readability: body text and controls meet normal-text contrast on light surfaces.
- Screen-reader semantics: headings, labels, buttons, and status live region.
- Reduced motion and sensory considerations: no required animation.

## Responsive behavior
- Supported breakpoints/devices: current desktop browsers; usable down to 680px.
- Layout adaptations: mode and route grids collapse to one column.
- Touch/hover differences: ordering is optimized for desktop drag; add/remove remains clickable.

## Interaction states
- Codex everyday flow: open the desktop shortcut, see the active global strategy, select an A/B/C/D recommendation or a named personal scheme, then Apply. Advanced model/role/prompt fields and detailed difficulty routing stay collapsed initially.
- Every Codex scheme explains suitable tasks, default role collaboration and quality/speed tradeoffs directly below its selection. Personal/current schemes inherit their selected mode's explanation, clearly marked as a default-strategy explanation; actual customized models are shown by the live routing preview. No additional dialog or button.
- Codex schemes: built-in recommendations contain the complete factory model and reasoning configuration. Named schemes store a mode and validated configuration in the user's Codex home. Saving or editing a scheme never activates it; Apply alone changes future dispatch. Existing preferences are exposed as the current configuration and are not rewritten on opening/upgrading.
- Codex editor: show the D model selector only for D; otherwise show model tiers in advanced settings. Roles include editable role instructions whose saved text is used by dispatch. The main coordinator's current host model cannot be changed here; explain that next to its controls. Switching schemes retains unsaved page drafts.
- D also offers one shared reasoning-effort selector beside its model. Choosing an effort updates all four existing role settings; choosing role/difficulty recommendations resets those effort overrides. Individual role edits remain possible and show an explicit mixed/custom state. No second config schema or runtime routing path. Current main-session effort, like its model, remains controlled by Codex task settings.
- Role defaults contain actionable context discovery, project knowledge lookup, bounded responsibilities and evidence-based outputs. Load project-specific knowledge as needed, investigate authorized black boxes when necessary, and feed verified findings back under the corpus rules. Keep simple work direct, review proportional, and preserve user-written prompts across upgrades.
- Codex reset: restore factory defaults into a draft with an explicit Apply; retain named personal schemes. Saving a named scheme and applying a scheme are distinct contextual actions, not duplicated global Save buttons.
- Codex launch: the desktop shortcut starts the local service when needed and reopens the existing authenticated service on repeated launches. A small local instance record and OS file lock suffice; no daemon or background updater.
- Codex route previews use the launcher's resolver, name the actual GPT-6 models/efforts, and follow draft edits without saving or contacting providers. Restoring recommendations replaces the whole scheme configuration, not merely role overrides.
- Loading: short inline status.
- Empty: built-in defaults always provide usable models.
- Error: one concise toast; keep edits intact.
- Success: persistent status names the saved destination; transient toast is reserved for actions and errors.
- Disabled: disabled models remain visible in the library and unavailable to new routing; disabling is rejected if the active mode would have a route with no enabled model.
- Mode switching: an unusable non-single target opens for editing and explains that enabled models are required before saving; single-model selects the first enabled model when its saved choice is unavailable.
- Offline/slow network: all assets and configuration operations are local.

## Content voice
- Tone: short, direct Chinese labels.
- Terminology: 模式、首选模型、启用模型优先级、项目配置、用户默认.
- Microcopy rules: explain consequences, not implementation details.

## Implementation constraints
- Framework/styling system: Python standard library plus one self-contained HTML/CSS/JS asset.
- Design-token constraints: keep tokens local and minimal.
- Performance constraints: no framework, build step, remote asset, or background daemon.
- Compatibility constraints: Windows, macOS, and Linux browsers; ZCode/Codex storage remains isolated.
- Test/screenshot expectations: validate mode selection, split role rendering, strict single-model selection, preset recovery, and save behavior with a local smoke.

## Open questions
- None for this iteration.
