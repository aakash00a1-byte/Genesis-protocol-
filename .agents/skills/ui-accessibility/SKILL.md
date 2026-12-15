---
name: ui-accessibility
description: >
  Audit and improve web and mobile interfaces for usability, accessibility,
  responsive behavior, and honest system-state communication.
triggers:
  - accessibility
  - UX audit
  - UI review
  - responsive design
  - WCAG
---

# UI Accessibility and Experience

## Workflow
1. Identify user goals, page inventory, primary journeys, and real backend states.
2. Check semantic structure, keyboard navigation, visible focus, labels, names, and error recovery.
3. Check contrast, text scaling, reduced motion, touch targets, and screen-reader announcements.
4. Test narrow mobile widths, landscape, desktop, loading, empty, error, and offline states.
5. Ensure controls perform their advertised actions and destructive actions require confirmation.
6. Use live data only; clearly label unavailable integrations and avoid fabricated activity.
7. Run automated accessibility checks, then manually inspect keyboard and assistive-technology flows.
8. Report issues by severity with exact route, reproduction steps, and evidence.

## Guardrails
Do not replace functional controls with decorative holograms or animations. Motion must respect reduced-motion preferences.
