//! Python's string rules where a decision depends on them.

/// `str.strip()`: Unicode white space and the separators U+001C to U+001F.
pub(crate) fn strip(text: &str) -> &str {
    text.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `len()`: characters, not bytes.
pub(crate) fn length(text: &str) -> usize {
    text.chars().count()
}
