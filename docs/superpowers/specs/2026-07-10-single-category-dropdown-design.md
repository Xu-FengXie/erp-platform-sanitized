# Single Category Dropdown Design

## Goal

Replace the visible multi-select material category cascade with one compact dropdown control, and reduce the visual gap between category codes and names in both left trees.

## Category Control

The shared `CategoryCascade` component keeps its hidden `category_prefix` input and existing public controller methods. Visually it exposes one trigger button. Opening the trigger shows one popover containing the current path, a back button when below the root level, and only the direct options for the active level.

Selecting a parent enters its direct children without closing the popover. Selecting a leaf commits the category and closes the popover. The trigger shows the committed full code and category name; imported raw material codes and pending-code values remain stored in the hidden input and keep their existing warning behavior.

The popover closes on outside click or Escape and uses the same component in the main single-material form, main batch suggestions, and share batch suggestions.

## Tree Spacing

Remove the fixed minimum width reserved for the code column. Code and name use `max-content` plus a 5px gap, so short codes no longer leave a large empty area while long codes still remain intact.

## Verification

- Unit-style browser component tests verify one visible trigger, drill-down, back navigation, leaf selection, and value restoration.
- CSS tests verify one-box dropdown styling and compact main/share tree columns.
- Playwright verifies desktop and mobile layout, outside-click behavior, and absence of horizontal overflow.
