# When may a new model replace the current one?

Written on 24 December 2026, before a second model version existed. The code is in `src/gridcast/mlops/promotion.py`.

The model in use is called the **champion**. Every new version is trained without the **last 28 days** of known prices. Then the champion and the new version forecast exactly those 28 days.

The new version becomes champion only if **all** of these are true:

1. **Fair comparison:** the champion was not trained on any of the 28 days either.
2. **Clean data:** the latest quality report has no failed critical check.
3. **Better overall:** its MAE is at least **1%** lower.
4. **Not clearly worse on negative prices:** its MAE there is at most **5%** higher. Checked only if there were at least 20 such hours.
5. **Not clearly worse on high prices:** the same limit for the 5% most expensive hours of the 28 days.

Otherwise the champion stays. The new version is still saved, together with the reason it was refused.

**The first version** has no champion to beat. It is accepted because its settings won the validation and passed the final test (see `results/`).

**Why not the fixed limit of 138.47 EUR/MWh for high prices?** In the final test year 36% of the hours were above it. A limit that moves with the 28 days always means "the most expensive hours".

**What this cannot do:** 28 days are a small sample from one season. The rules prevent clear mistakes; they do not prove that a model is better in general.
