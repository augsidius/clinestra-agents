# UI blocks

An agent can answer with typed blocks as well as text: a trend chart, a medication list, an alert. Blocks are data, never markup or script. Your app draws them with its own components.

```json
{"type": "score", "props": {"name": "mMRC dyspnoea", "value": 2, "max": 4, "band": "Moderate", "status": "warning"}}
```

## Get blocks

| From | How |
|---|---|
| `POST /v1/ai/agents/{agent_id}/chat` | Read `ui_blocks` in the response |
| `POST /v1/chat/completions` | Send `"metadata": {"ui_blocks": "true"}`, then read `clinestra.ui_blocks` |

The agent needs `render_blocks` among its tools. The preset agents for staff have it.

## Draw them

`GET /v1/ai/content-blocks` returns every type with its JSON Schema and an example. Use the schema to type your components and the example to test them.

```tsx
const components = { score: Score, alert: Alert, trend_chart: TrendChart };

export function Blocks({ blocks }) {
  return blocks.map((block, i) => {
    const Component = components[block.type];
    return Component ? <Component key={i} {...block.props} /> : null;
  });
}
```

The server drops unknown types, trims each block to its schema and sends at most 12 blocks in an answer. Render the values as text, not as HTML.

## Block types

| Type | Use | Required |
|---|---|---|
| `patient_header` | Top of a patient answer: who, key tags and overall risk | `name` |
| `stat_grid` | 2-4 headline numbers (latest readings, counts) with status and trend | `items` |
| `observation_table` | Vitals or lab results with reference ranges and flags | `rows` |
| `trend_chart` | A reading over time (one or two series), optionally with a target band | `series` |
| `score` | A clinical score or risk estimate with its band and meaning | `name`, `value` |
| `condition_list` | Problem list with status, onset and severity | `items` |
| `medication_list` | Current regimen: drug, dose, frequency, status | `items` |
| `care_plan_progress` | Goals with current vs target and percent progress | `goals` |
| `checklist` | Tasks, pending actions or due items with status | `items` |
| `timeline` | Recent events in date order (visits, results, changes) | `items` |
| `alert` | One red flag or important caution. Use sparingly | `title` |
| `key_value` | Short labelled facts (occupation, allergies, contacts) | `items` |
| `table` | Anything tabular that no other component fits | `columns`, `rows` |
| `actions` | Buttons that open a console screen for the user | `items` |

`status` and similar fields take one of `normal`, `info`, `warning`, `critical`, `done`, `pending`, `overdue` or `inactive`.
