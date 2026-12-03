# agency

The brand switcher for one install of AI Blocks D2C OS. A single brand is just an agency with one brand.
The full guide is `docs/AGENCY.md`.

| File | In git? | What it holds |
|---|---|---|
| `brands.example.yaml` | yes | The shape of the brand list |
| `brands.yaml` | no | The real list (it names clients) |
| `active_brand` | no | The one brand every command works on right now |

```bash
python -m core.pack init brand-02 --currency INR --store shopify   # adds the brand and its clients/brand-02/ folder
python -m core.pack brands                                         # list brands, * marks the active one
python -m core.pack switch brand-02                                # work on brand-02 only
```

Code reaches brand files only through `core.pack.agency.BrandScope`, which refuses any path outside
`clients/<active brand>/`. That is what keeps Brand A's data out of Brand B's runs.
