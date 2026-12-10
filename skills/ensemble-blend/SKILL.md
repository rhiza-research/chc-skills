---
name: ensemble-blend
description: "Pool the members of two or more ensemble forecasts (e.g. ECMWF, GEFS, ICON) into one grand ensemble with a weight per model, optionally per lead (week1, week2, ...). Each member of model k counts w_k / N_k, so models with different member counts combine correctly. Writes either an ordinary equal-weight ensemble of about 100-200 members in which members repeat in proportion to their weight (low-weight models contribute a random draw of their members), or every member once with a member_weight coordinate. Use for a multi-model probabilistic blend: exceedance probabilities, quantiles or spread from several models with blend weights."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/ensemble_blend.py *)
metadata:
  catalog-group: transforms
---

# ensemble-blend

Combines several ensemble forecasts into one grand ensemble (a weighted linear pool). Members are never averaged or matched across models; each model's members are pooled with that model's share of the weight.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/ensemble_blend.py -i A.zarr -i B.zarr [-i ...] -o OUT.zarr \
  [--label NAME ...] [--weights W.json | --weight NAME=W ...] [-v VAR] \
  [--method copies|weighted] [--members M | --max-error 0.03] [--seed 0]
```

### Arguments
- `--input`, `-i` — one ensemble forecast per model (repeat, at least twice). Each has a member dim (`number`, `member` or `realization`; none = one member) and a lead axis: `step` with a scalar or single init `time`, or `time` of valid dates. All inputs use the same lead axis kind and the same grid (or stations).
- `--label` — a name per `-i`, in order; these are the names in `--weights`. Default: the file name up to `_weekly`, `_daily`, `_monthly` or `_init` (`gefs_weekly_init2026-11-30.zarr` → `gefs`).
- `--weights` — a JSON file or JSON text. Either one weight per model for every lead, `{"ecmwf": 0.5, "gefs": 0.3, "icon": 0.2}`, or one entry per lead, `{"week1": {"ecmwf": 0.6, "gefs": 0.4}, "week2": {...}}` (the format `blend` and `blend-interface` write; keys `weekN`, `leadN` or `N` are 1-based positions along the blended lead axis). Weights are scaled to add to 1 per lead. A model missing from an entry gets 0. Default: equal weights.
- `--weight` — `NAME=W` (repeat): one weight per model for every lead, instead of `--weights`.
- `--variable`, `-v` — the variable to blend. Default: each input's first data variable.
- `--method` — `copies` (default): an ordinary ensemble where every member counts the same and members repeat in proportion to their weight, for any skill that treats members as equal. `weighted`: every member once, with its weight as the `member_weight` coord; exact, but only weight-aware calculations use it.
- `--members` — `copies` only: the size of the blended ensemble, instead of `--max-error`. Default: the smallest size (up to 1000) whose probabilities stay within `--max-error` of the exact weighted pool. A model with fewer slots than members gets that many of its members drawn at random, so low-weight models with many members no longer inflate the ensemble: for Cumulus/GEFS/KMSA (30/31/101 members, weights 0.66/0.28/0.06) the default is 177 members with 11 KMSA members drawn.
- `--max-error` — `copies` only: the probability error that 95% of events stay within, which sets the default size (see Notes). Default: `0.03`. Smaller gives a larger ensemble.
- `--seed` — `copies` only: seed for drawing the members of models with fewer slots than members, and the members that get one extra copy when a model's slots do not divide evenly. Default: `0`.
- `--output`, `-o` — output Zarr.

### Output
- The variable on `(number, step or time, space...)`, in the first input's units (other inputs are converted; incompatible units exit 2), `long_name` ending in `(grand ensemble)`. With `step`, the scalar `time` is the first input's init.
- `--method copies`: `number` 0..M-1 with coords `source_model` and `source_member` on `(lead, number)`, since a slot can come from a different member at each lead when the weights change by lead.
- `--method weighted`: every member once, with `member_weight` on `(lead, number)` (sums to 1 per lead; 0 where a model has no data), and `source_model`, `source_member` on `number`.
- Attrs: `ensemble_blend_weights` (JSON, the weights used per lead after rescaling), `ensemble_blend_members` (members per model), `ensemble_blend_method`, `ensemble_blend_weight_source` (`given` or `equal`), `ensemble_blend_inits` (each model's init) for `step` inputs, for `copies` `ensemble_blend_probability_error_95` (the estimate below), and for `copies` that keep every member also `ensemble_blend_max_probability_error` (a hard bound for any event).
- stderr: the weights and member counts per lead, and for `copies` how far the model shares are off, the 95% probability error, and which models had members drawn (`KMSA 11 of 101`).

### Notes
- How copies work: model k gets `n_k = M × w_k` slots (rounded so they add to M). Each of its `N_k` members fills `floor(n_k / N_k)` of them, and the remaining `e_k = n_k mod N_k` slots go to members drawn at random without replacement (one extra copy each). When `n_k < N_k` that draw is all of the model's slots: only `n_k` of its members are used. With weights 0.6 / 0.4, 4 and 2 members, and 20 slots, every A member appears 3 times and every B member 4 times: exactly the weighted pool.
- The 95% probability error: only the random draw and the rounding of the shares move a probability off the exact weighted pool. For an event a fraction `p_k` of model k's members have, the drawn count is hypergeometric with variance `e_k p_k(1-p_k)(N_k-e_k)/(N_k-1)`; with `p(1-p) <= 1/4` (worst case, the event is not known in advance) the standard deviation of the probability is at most `sqrt(Σ e_k(N_k-e_k)/(N_k-1)) / (2M)`. The estimate is 1.96 times that plus half a count (`0.5/M`, as the error moves in steps of `1/M`), plus `½ Σ |n_k/M - w_k|` for the rounded shares, at the worst lead. In tests on real ensembles the error stayed within it for over 95% of pixels and events; most probabilities are much closer.
- With the same weights at every lead, each slot is the same source member at every lead, so a member's sequence over leads stays one model run. With weights that change by lead, or a model that has no data at some leads (a shorter forecast), the slots are dealt again at that lead and almost every slot switches to another run. That is fine for per-lead statistics (weekly totals, weekly exceedance), not for statistics across leads such as spells or multi-week totals. For those, blend only models that cover every lead, with one weight set across leads, or use `--method weighted`, which keeps every member intact.
- A model with no data at a lead (shorter forecast, all NaN) gets weight 0 there, and the other weights at that lead are scaled up to add to 1 (noted on stderr). A lead where no weighted model has data exits 2.
- Members that are NaN everywhere (padding from stacking ensembles of different size) are dropped.
- Inputs must be on one grid or station set: regrid first (e.g. coarsen `--reference-grid`). Leads are matched by label: same `step` values, or the same valid dates on `time`. Use the same window length (weekly totals with weekly totals).
- Bias differences between models show up as extra spread in the pool. Bias-correct the models first if their climates differ.
- With `--method weighted`, statistics need the weights: in xarray, `da.weighted(ds.member_weight).mean("number")`. Plain averaging over `number` ignores them.
- A probability from the blend equals the weighted sum of each model's own probability: `P = Σ w_k P_k`. For one threshold, that is a shortcut that needs no pooled ensemble.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/ensemble_blend.py -i ecmwf_weekly.zarr -i gefs_weekly.zarr -i icon_weekly.zarr \
  --weights blend_weights_2026-11-30.json -o grand_ensemble_weekly.zarr
```
Pools the 101 ECMWF, 31 GEFS and 40 ICON members of each week with that week's weights into one equal-weight ensemble, ICON sitting out the weeks it does not reach. Good for weekly totals and weekly probabilities; for dry spells or multi-week totals, pass one weight set for all weeks and leave out ICON.
