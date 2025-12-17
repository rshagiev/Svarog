export function normalizeDomainKey(value) {
    if (!value) {
        return "";
    }
    return value.toString().trim().toLowerCase();
}

export function selectPersonaDomain(accessibleKeys, recommendedKey) {
    const normalizedAccessible = Array.from(
        new Set((accessibleKeys || []).map(normalizeDomainKey).filter(Boolean))
    );
    const recommended = normalizeDomainKey(recommendedKey);
    if (recommended && normalizedAccessible.includes(recommended)) {
        return {
            domainKey: recommended,
            showBanner: false,
            missingKey: null,
        };
    }
    const fallback = normalizedAccessible[0] || "generic";
    return {
        domainKey: fallback,
        showBanner: Boolean(recommended),
        missingKey: recommended || null,
    };
}
