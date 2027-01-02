# The merit-order study in docs/merit-order-plan.md. Checks that the plan is unchanged, joins the local
# SMARD export with the ERA5 indices, fits M1-M4 and the checks, and writes results/merit_order.json
# and two charts in docs/img/.
# Run from the repository root: Rscript analysis/merit_order/study.R
source("analysis/merit_order/functions.R")
suppressPackageStartupMessages(library(ggplot2))

PLAN <- "docs/merit-order-plan.md"
plan_hash <- sha256(PLAN)
if (plan_hash != readLines("analysis/merit_order/plan.sha256")) stop(PLAN, " changed after it was frozen")

d <- study_table(read_smard("data/merit_order/smard_hourly.csv"), read_weather("analysis/merit_order/era5_weather.csv.gz"))
main <- d[(main)]
m <- fit_models(d)

# Rounded for the JSON file; the charts use full precision (digits = NULL), so nothing is rounded twice.
both <- function(model, wind = "wind", solar = "solar", digits = 3) {
  r <- function(e) if (is.null(digits)) e else lapply(e, round, digits)
  list(wind = r(effect(model, wind)), solar = r(effect(model, solar)))
}
by_year <- lapply(names(m$m4), function(y) {
  c(list(year = as.integer(y), hours = nobs(m$m4[[y]])), both(m$m4[[y]]),
    list(first_stage_f = as.list(round(first_stage_f(m$m4[[y]]), 1))))
})
year_wind <- sapply(by_year, function(x) x$wind$estimate)
f_main <- first_stage_f(m$m3)
f_years <- sapply(m$m4, first_stage_f)
hausman <- fitstat(m$m3, ~wh, simplify = FALSE)$wh
effects <- list(
  m1_naive = both(m$m1),
  m2_controls = both(m$m2),
  m3_weather = both(m$m3),
  c3_forecasts = both(m$c3, "wind_fc", "solar_fc")
)
sd_gw <- c(wind = sd(main$wind), solar = sd(main$solar))

# Exploratory, not in the plan. Chosen after C2 failed for solar and before seeing its result: hour of
# day x week of year instead of x month, because sunrise and sunset shift within a month.
d[, week_of_year := as.integer(format(date, "%V"))]
fine <- sub("hour^month", "hour^week_of_year", FIXED_EFFECTS, fixed = TRUE)
fine_placebo <- feols(
  model_formula(
    "price ~ load + wind_onshore_index + wind_offshore_index + solar_index +",
    "wind_onshore_lead + wind_offshore_lead + solar_lead |", fine
  ),
  d[(placebo)],
  cluster = ~week
)
fine_m3 <- feols(
  model_formula(
    "price ~ load |", fine,
    "| wind + solar ~ i(year, wind_onshore_index) + i(year, wind_offshore_index) + i(year, solar_index)"
  ),
  d[(main)],
  cluster = ~week
)

results <- list(
  plan = list(file = PLAN, sha256 = plan_hash),
  units = "EUR/MWh per GW of hourly output; 95% intervals with standard errors clustered by week",
  window = format(range(main$date)),
  hours = list(
    in_window = nrow(d), complete = nrow(main), dropped_missing = nrow(d) - nrow(main), m3 = nobs(m$m3),
    placebo = sum(d$placebo), forecasts = sum(d$forecast)
  ),
  weeks = uniqueN(main$week),
  effects = effects,
  by_year = by_year,
  per_standard_deviation = list(
    wind_gw = round(sd_gw[["wind"]], 2),
    solar_gw = round(sd_gw[["solar"]], 2),
    wind_eur_mwh = round(effects$m3_weather$wind$estimate * sd_gw[["wind"]], 2),
    solar_eur_mwh = round(effects$m3_weather$solar$estimate * sd_gw[["solar"]], 2)
  ),
  checks = list(
    c1_first_stage_f = list(
      m3 = as.list(round(f_main, 1)),
      lowest_by_year = round(min(f_years), 1),
      passed = all(f_main >= 10) && all(f_years >= 10)
    ),
    c2_placebo = placebo_check(m$c2),
    c4_wu_hausman = list(stat = round(hausman$stat, 2), p = signif(hausman$p, 3))
  ),
  exploratory = list(
    note = "Not in the plan: hour x week of year instead of hour x month, added after C2 failed for solar",
    c2_placebo = placebo_check(fine_placebo),
    m3_weather = both(fine_m3)
  ),
  expectations = list(
    e1_both_lower_the_price = effects$m3_weather$wind$high < 0 && effects$m3_weather$solar$high < 0,
    e2_weather_model_larger_than_controls = abs(effects$m3_weather$wind$estimate) > abs(effects$m2_controls$wind$estimate) &&
      abs(effects$m3_weather$solar$estimate) > abs(effects$m2_controls$solar$estimate),
    e3_wind_effect_largest_in_2022 = by_year[[which.min(year_wind)]]$year == 2022
  ),
  software = list(
    R = paste(R.version$major, R.version$minor, sep = "."),
    fixest = format(packageVersion("fixest")),
    data.table = format(packageVersion("data.table"))
  )
)
jsonlite::write_json(results, "results/merit_order.json", auto_unbox = TRUE, pretty = TRUE, digits = NA)

# ---- Charts (same style as the other charts in docs/img) ---------------------------------------

INK <- "#191919"
MUTED <- "#666666"
GRID <- "#e6e6e6"
BLUE <- "#257de0"
GREY <- "#8a8a8a"
SOURCE <- "Data: Bundesnetzagentur | SMARD.de; weather: Copernicus ERA5 via Open-Meteo.com; own calculations"

style <- theme_minimal(base_size = 11) +
  theme(
    text = element_text(colour = INK),
    plot.title = element_text(face = "bold", size = 13),
    plot.title.position = "plot",
    plot.caption = element_text(colour = MUTED, size = 8, hjust = 0),
    plot.caption.position = "plot",
    axis.text = element_text(colour = MUTED),
    axis.title = element_text(colour = MUTED),
    panel.grid.major.x = element_blank(),
    panel.grid.minor = element_blank(),
    panel.grid.major.y = element_line(colour = GRID, linewidth = 0.4),
    strip.text = element_text(face = "bold", hjust = 0, size = 11),
    legend.position = "none"
  )

tidy <- function(rows) {
  rbindlist(lapply(rows, function(x) {
    data.table(label = x$label, variable = c("Wind", "Solar"), estimate = c(x$wind$estimate, x$solar$estimate),
      low = c(x$wind$low, x$solar$low), high = c(x$wind$high, x$solar$high))
  }))
}

years <- tidy(lapply(names(m$m4), function(y) c(both(m$m4[[y]], digits = NULL), label = y)))
years[, year := as.integer(label)]
p <- ggplot(years, aes(year, estimate)) +
  geom_hline(yintercept = 0, colour = MUTED, linewidth = 0.4) +
  geom_linerange(aes(ymin = low, ymax = high), colour = BLUE, linewidth = 1.2) +
  geom_point(colour = BLUE, size = 2.6) +
  facet_wrap(~ factor(variable, c("Wind", "Solar")), nrow = 1) +
  scale_x_continuous(breaks = years[variable == "Wind", year], labels = function(x) ifelse(x == 2026, "2026*", x)) +
  labs(
    title = "How much 1 GW more output lowered the day-ahead price, per year",
    x = NULL, y = "EUR/MWh per GW",
    caption = paste0("Weather instruments (model M4), 95% intervals. *2026 up to 30 November.\n", SOURCE)
  ) +
  style
ggsave("docs/img/merit_order_by_year.png", p, width = 8, height = 4.4, dpi = 150, bg = "white")

labels <- c(
  m1_naive = "Naive: no controls", m2_controls = "With controls",
  m3_weather = "Weather instruments (main)", c3_forecasts = "Grid operators' forecasts"
)
full <- list(
  m1_naive = both(m$m1, digits = NULL), m2_controls = both(m$m2, digits = NULL),
  m3_weather = both(m$m3, digits = NULL), c3_forecasts = both(m$c3, "wind_fc", "solar_fc", digits = NULL)
)
models <- tidy(lapply(names(full), function(k) c(full[[k]], label = labels[[k]])))
models[, label := factor(label, rev(labels))]
p <- ggplot(models, aes(estimate, label, colour = label == labels[["m3_weather"]])) +
  geom_vline(xintercept = 0, colour = MUTED, linewidth = 0.4) +
  geom_linerange(aes(xmin = low, xmax = high), linewidth = 1.2) +
  geom_point(size = 2.6) +
  geom_text(aes(label = sprintf("%.2f", estimate)), colour = INK, vjust = -1, size = 3.2) +
  facet_wrap(~ factor(variable, c("Wind", "Solar")), nrow = 1) +
  scale_colour_manual(values = c(`TRUE` = BLUE, `FALSE` = GREY)) +
  labs(
    title = "The price change per GW of output, estimated four ways",
    x = "EUR/MWh per GW", y = NULL,
    caption = paste0(sprintf("%s to %s, %s hours, 95%% intervals.\n", results$window[1], results$window[2],
      format(nrow(main), big.mark = ",")), SOURCE)
  ) +
  style +
  theme(
    panel.grid.major.y = element_blank(),
    panel.grid.major.x = element_line(colour = GRID, linewidth = 0.4),
    panel.spacing = unit(2, "lines")
  )
ggsave("docs/img/merit_order_models.png", p, width = 8, height = 4.2, dpi = 150, bg = "white")

cat(jsonlite::toJSON(results[c("hours", "checks", "exploratory", "expectations")],
  auto_unbox = TRUE, pretty = TRUE, digits = NA
), "\n")
