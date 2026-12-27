//! Computes Pearson chi-square (1 df) and p-value for sample ratio mismatch checks. The Rust version of `check_sample_ratio_mismatch` in `src/survey_runtime/campaign_incrementality.py`.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;

/// Error returned when user counts overflow or inputs violate domain constraints.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum IncrementalityError {
    /// Raised when `treatment_users` or `control_users` is less than 1.
    InvalidUserCount,
    /// Raised when `expected_treatment_share` is non-finite or outside `(0.0, 1.0)`.
    InvalidShare,
    /// Raised when summing `treatment_users` and `control_users` overflows `i64`.
    Overflow,
}

impl fmt::Display for IncrementalityError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidUserCount => {
                write!(f, "treatment_users and control_users must be >= 1")
            }
            Self::InvalidShare => {
                write!(f, "expected_treatment_share must be finite and in (0, 1)")
            }
            Self::Overflow => write!(f, "total user count overflows i64"),
        }
    }
}

impl Error for IncrementalityError {}

/// Returns `(chi2, p_value)` for a two-arm sample ratio mismatch test (1 degree of freedom).
pub fn check_sample_ratio_mismatch(
    treatment_users: i64,
    control_users: i64,
    expected_treatment_share: f64,
) -> Result<(f64, f64), IncrementalityError> {
    if treatment_users < 1 || control_users < 1 {
        return Err(IncrementalityError::InvalidUserCount);
    }
    if !expected_treatment_share.is_finite()
        || expected_treatment_share <= 0.0
        || expected_treatment_share >= 1.0
    {
        return Err(IncrementalityError::InvalidShare);
    }
    let total = treatment_users
        .checked_add(control_users)
        .ok_or(IncrementalityError::Overflow)?;
    let total_f = total as f64;
    let t_f = treatment_users as f64;
    let c_f = control_users as f64;
    let exp_t = total_f * expected_treatment_share;
    let exp_c = total_f * (1.0 - expected_treatment_share);
    let dt = t_f - exp_t;
    let dc = c_f - exp_c;
    let chi2 = (dt * dt) / exp_t + (dc * dc) / exp_c;
    let p_val = erfc_approx((chi2 / 2.0).sqrt());
    Ok((chi2, p_val))
}

/// Computes `erfc(x)` for `x >= 0` using the power series for small `x`
/// and Laplace's continued fraction for `x >= 2.0` (double-precision accuracy).
fn erfc_approx(x: f64) -> f64 {
    if x <= 0.0 {
        return 1.0;
    }
    if x > 27.0 {
        return 0.0;
    }
    let x2 = x * x;
    let two_over_sqrt_pi = std::f64::consts::FRAC_2_SQRT_PI;
    if x < 2.0 {
        // erf(x) = (2/sqrt(pi)) * x * sum_{n=0}^\infty (-x^2)^n / (n! * (2n + 1))
        let mut term = 1.0;
        let mut sum = 1.0;
        for n in 1..100 {
            term *= -x2 / (n as f64);
            let contrib = term / (2 * n + 1) as f64;
            sum += contrib;
            if contrib.abs() < 1e-16 * sum.abs() {
                break;
            }
        }
        let erf = (two_over_sqrt_pi * x * sum).clamp(-1.0, 1.0);
        return (1.0 - erf).max(0.0);
    }
    // Modified Lentz continued fraction for erfc(x) = (exp(-x^2)/sqrt(pi)) * 1/(x + (1/2)/(x + (2/2)/(x + ...)))
    let mut b = x;
    let mut c = 1.0 / 1e-30;
    let mut d = 1.0 / b;
    let mut h = d;
    for n in 1..100 {
        let a = (n as f64) * 0.5;
        b = x;
        d = a * d + b;
        if d.abs() < 1e-30 {
            d = 1e-30;
        }
        c = b + a / c;
        if c.abs() < 1e-30 {
            c = 1e-30;
        }
        d = 1.0 / d;
        let delta = d * c;
        h *= delta;
        if (delta - 1.0).abs() < 1e-15 {
            break;
        }
    }
    ((-x2).exp() * (1.0 / std::f64::consts::PI.sqrt()) * h).clamp(0.0, 1.0)
}
