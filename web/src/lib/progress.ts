// Honest numbers (spec section 16): no rate shows under the minimum sample.

/**
 * The fewest first emails a reply rate needs before a percent shows. It is the same bar as the API's
 * `min_requests` (outreach/api/config.toml, 30), which Progress gets as `enough`. Done's metrics carry no
 * `enough`, so Done asks this instead; if the config bar moves, move this with it.
 */
export const MIN_SAMPLE = 30;
