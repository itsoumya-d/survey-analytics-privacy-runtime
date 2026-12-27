use check_sample_ratio_mismatch::*;

#[test]
fn normal_exact_split_gives_zero_chi2_and_unit_p_value() {
    let (chi2, p_val) = check_sample_ratio_mismatch(500, 500, 0.5).expect("valid");
    assert!(chi2.abs() < 1e-12);
    assert!((p_val - 1.0).abs() < 1e-12);
}

#[test]
fn normal_imbalanced_split_matches_known_chi2() {
    let (chi2, p_val) = check_sample_ratio_mismatch(600, 400, 0.5).expect("valid");
    assert!((chi2 - 40.0).abs() < 1e-9);
    assert!(p_val < 1e-9);
}

#[test]
fn zero_and_negative_user_counts_are_rejected() {
    assert_eq!(
        check_sample_ratio_mismatch(0, 100, 0.5),
        Err(IncrementalityError::InvalidUserCount)
    );
    assert_eq!(
        check_sample_ratio_mismatch(100, -1, 0.5),
        Err(IncrementalityError::InvalidUserCount)
    );
}

#[test]
fn invalid_share_boundaries_are_rejected() {
    assert_eq!(
        check_sample_ratio_mismatch(50, 50, 0.0),
        Err(IncrementalityError::InvalidShare)
    );
    assert_eq!(
        check_sample_ratio_mismatch(50, 50, 1.0),
        Err(IncrementalityError::InvalidShare)
    );
    assert_eq!(
        check_sample_ratio_mismatch(50, 50, f64::NAN),
        Err(IncrementalityError::InvalidShare)
    );
}

#[test]
fn overflow_total_users_returns_error() {
    assert_eq!(
        check_sample_ratio_mismatch(i64::MAX, 1, 0.5),
        Err(IncrementalityError::Overflow)
    );
}

#[test]
fn limit_tiny_split_and_symmetry_property() {
    let (c1, p1) = check_sample_ratio_mismatch(12, 8, 0.4).expect("valid");
    let (c2, p2) = check_sample_ratio_mismatch(8, 12, 0.6).expect("valid");
    assert!((c1 - c2).abs() < 1e-12);
    assert!((p1 - p2).abs() < 1e-12);
}

#[test]
fn limit_large_skew_clamps_p_value_without_nan() {
    let (chi2, p_val) = check_sample_ratio_mismatch(9900, 100, 0.5).expect("valid");
    assert!(chi2 > 9000.0);
    assert!((0.0..=1.0).contains(&p_val));
}
