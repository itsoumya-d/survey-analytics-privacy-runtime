# Notes: check_sample_ratio_mismatch

This crate ports `check_sample_ratio_mismatch` from `src/survey_runtime/campaign_incrementality.py` into safe, standard-library Rust, computing the 1-df Pearson chi-square statistic and p-value for test/control allocation splits.

## Design decisions

1. **Pure-stdlib `erfc` approximation**: Because `f64::erfc` is not stabilized in Rust's standard library, `erfc_approx` combines the alternating Maclaurin series for `x < 2.0` with modified Lentz continued-fraction evaluation for `x >= 2.0`, matching Python's `math.erfc` to double precision with zero external crates.
2. **Checked integer addition (`i64::checked_add`)**: Summing `treatment_users` and `control_users` returns `IncrementalityError::Overflow` instead of wrapping or panicking when counts exceed `i64::MAX`.
3. **Explicit domain validation with `#![forbid(unsafe_code)]`**: Zero or negative counts return `InvalidUserCount` and non-finite or out-of-range shares outside `(0, 1)` return `InvalidShare`, mirroring Python's `IncrementalityError` checks without `unwrap`, `expect`, or `panic`.

## Interviewer questions

1. Q: Why split `erfc_approx` at `x = 2.0` instead of using only the power series?
   A: The power series suffers severe catastrophic cancellation for large `x` due to alternating signs, whereas the continued fraction converges cleanly for `x >= 2.0` and keeps values accurate across extreme SRM skews.
2. Q: How is the p-value related to the chi-square statistic here?
   A: For one degree of freedom, a chi-square variable equals the square of a standard normal variable, so `P(Chi2_1 >= x)` equals `erfc(sqrt(x / 2))`.
3. Q: What happens when `treatment_users + control_users` overflows `i64`?
   A: The function checks the sum with `checked_add` and returns `Err(IncrementalityError::Overflow)` instead of panicking in debug mode or wrapping in release mode.
