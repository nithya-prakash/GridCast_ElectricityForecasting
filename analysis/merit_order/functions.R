# Shared code for the merit-order study (docs/merit-order-plan.md): time and calendar, weather
# indices, the study table and the models. Used by fetch_weather.R, study.R and the tests.
suppressPackageStartupMessages({
  library(data.table)
  library(fixest)
})

BERLIN <- "Europe/Berlin"
WINDOW <- as.Date(c("2019-01-01", "2026-11-30"))
LEAD_HOURS <- 168L
FIXED_EFFECTS <- "hour^month + hour^day_type + week + temp_band"

POINTS <- data.table(
  point = c(
    "husum", "aurich", "guestrow", "uckermark", "boerde", "german_bight", "baltic_sea",
    "munich", "nuremberg", "stuttgart", "cologne", "leipzig", "berlin", "hamburg"
  ),
  role = c(rep("onshore", 5), rep("offshore", 2), rep("city", 7)),
  lat = c(54.50, 53.45, 53.80, 53.20, 52.10, 54.25, 54.75, 48.15, 49.45, 48.80, 50.95, 51.35, 52.50, 53.55),
  lon = c(9.05, 7.50, 12.20, 13.85, 11.30, 6.50, 13.50, 11.55, 11.10, 9.20, 6.95, 12.40, 13.40, 10.00)
)

# ---- Time and calendar ------------------------------------------------------------------------

# Reads "2019-03-31T01:00:00Z" (SMARD export) and "2019-03-31T01:00" (Open-Meteo, GMT) as UTC.
parse_utc <- function(x) {
  out <- as.POSIXct(sub("Z$", "", x), format = "%Y-%m-%dT%H:%M", tz = "UTC")
  if (anyNA(out[!is.na(x)])) stop("unreadable timestamps, e.g. ", x[is.na(out) & !is.na(x)][1])
  out
}

# Easter Sunday in the Gregorian calendar (anonymous algorithm, as in Meeus).
easter <- function(year) {
  a <- year %% 19
  b <- year %/% 100
  c <- year %% 100
  h <- (19 * a + b - b %/% 4 - (b - (b + 8) %/% 25 + 1) %/% 3 + 15) %% 30
  l <- (32 + 2 * (b %% 4) + 2 * (c %/% 4) - h - c %% 4) %% 7
  m <- (a + 11 * h + 22 * l) %/% 451
  month <- (h + l - 7 * m + 114) %/% 31
  day <- (h + l - 7 * m + 114) %% 31 + 1
  as.Date(sprintf("%04d-%02d-%02d", year, month, day))
}

# The nine national public holidays.
holidays_de <- function(years) {
  e <- easter(years)
  fixed <- function(month_day) as.Date(paste0(years, "-", month_day))
  sort(unique(c(
    fixed("01-01"), e - 2, e + 1, fixed("05-01"), e + 39, e + 50, fixed("10-03"), fixed("12-25"), fixed("12-26")
  )))
}

# Monday to Sunday, "holiday", or "year_end" (24 and 27-31 December). Holidays come first.
day_type <- function(date) {
  weekday <- c("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
  out <- weekday[as.POSIXlt(date)$wday + 1]
  out[format(date, "%m-%d") %in% c("12-24", "12-27", "12-28", "12-29", "12-30", "12-31")] <- "year_end"
  out[date %in% holidays_de(unique(as.integer(format(date, "%Y"))))] <- "holiday"
  out
}

# Adds the Berlin market date, hour, month, year, ISO week and day type of each UTC hour.
add_calendar <- function(d) {
  local <- as.POSIXlt(d$hour_start, tz = BERLIN)
  date <- as.Date(format(d$hour_start, "%Y-%m-%d", tz = BERLIN))
  d[, `:=`(
    date = date,
    hour = local$hour,
    month = local$mon + 1L,
    year = local$year + 1900L,
    week = format(date, "%G-W%V"),
    day_type = day_type(date)
  )]
  d
}

# ---- Weather ----------------------------------------------------------------------------------

# Share of rated power of a generic turbine at wind speed v (m/s).
power_curve <- function(v, cut_in = 3, rated = 12, cut_out = 25) {
  share <- (pmin(v, rated)^3 - cut_in^3) / (rated^3 - cut_in^3)
  share[!is.na(v) & (v < cut_in | v > cut_out)] <- 0
  share
}

# One row per point and delivery hour h to h+1. ERA5 wind and temperature are instantaneous, so the
# hour uses the mean of h and h+1; radiation is the mean of the preceding hour, so it is taken from h+1.
point_hours <- function(raw) {
  w <- copy(raw)
  setorder(w, point, time)
  w[, `:=`(
    next_time = shift(time, type = "lead"),
    wind_next = shift(wind_speed_100m, type = "lead"),
    radiation_next = shift(shortwave_radiation, type = "lead"),
    temperature_next = shift(temperature_2m, type = "lead")
  ), by = point]
  w <- w[!is.na(next_time) & as.numeric(next_time) - as.numeric(time) == 3600]
  w[, .(
    point,
    hour_start = time,
    wind_power = (power_curve(wind_speed_100m) + power_curve(wind_next)) / 2,
    radiation = radiation_next / 1000,
    temperature = (temperature_2m + temperature_next) / 2
  )]
}

complete_mean <- function(x, expected) if (length(x) == expected && !anyNA(x)) mean(x) else NA_real_

# The national indices per delivery hour. An index is missing if any of its points is missing.
weather_indices <- function(raw, points = POINTS) {
  h <- merge(point_hours(raw), points[, .(point, role)], by = "point")
  n <- function(roles) sum(points$role %in% roles)
  out <- h[, .(
    wind_onshore_index = complete_mean(wind_power[role == "onshore"], n("onshore")),
    wind_offshore_index = complete_mean(wind_power[role == "offshore"], n("offshore")),
    solar_index = complete_mean(radiation[role != "offshore"], n(c("onshore", "city"))),
    temperature = complete_mean(temperature[role == "city"], n("city"))
  ), by = hour_start]
  setorder(out, hour_start)
  out
}

# ---- Study table ------------------------------------------------------------------------------

read_smard <- function(path) {
  d <- fread(path, colClasses = c(hour_start_utc = "character"))
  d[, hour_start := parse_utc(hour_start_utc)][, hour_start_utc := NULL]
  d
}

read_weather <- function(path) {
  w <- fread(path, colClasses = c(hour_start_utc = "character"))
  w[, hour_start := parse_utc(hour_start_utc)][, hour_start_utc := NULL]
  w
}

MAIN_COLUMNS <- c(
  "price", "wind", "solar", "load", "wind_onshore_index", "wind_offshore_index", "solar_index", "temperature"
)
LEAD_COLUMNS <- c("wind_onshore_lead", "wind_offshore_lead", "solar_lead")

# Joins SMARD (MWh per hour) and weather, converts to GW, adds the calendar and the week-later
# weather, and keeps the window. Flags which hours each model can use.
study_table <- function(smard, weather, window = WINDOW, lead_hours = LEAD_HOURS) {
  lead <- weather[, .(
    hour_start = hour_start - lead_hours * 3600,
    wind_onshore_lead = wind_onshore_index,
    wind_offshore_lead = wind_offshore_index,
    solar_lead = solar_index
  )]
  d <- merge(smard, weather, by = "hour_start", all.x = TRUE)
  d <- merge(d, lead, by = "hour_start", all.x = TRUE)
  d[, `:=`(
    wind = (wind_onshore + wind_offshore) / 1000,
    solar = solar / 1000,
    load = load_forecast / 1000,
    wind_fc = (wind_onshore_forecast + wind_offshore_forecast) / 1000,
    solar_fc = solar_forecast / 1000,
    temp_band = 2 * floor(pmin(pmax(temperature, -10), 34) / 2)
  )]
  add_calendar(d)
  d <- d[date >= window[1] & date <= window[2]]
  d[, `:=`(
    main = complete.cases(d[, MAIN_COLUMNS, with = FALSE]),
    placebo = complete.cases(d[, c(MAIN_COLUMNS, LEAD_COLUMNS), with = FALSE]),
    forecast = complete.cases(d[, c(MAIN_COLUMNS, "wind_fc", "solar_fc"), with = FALSE])
  )]
  setorder(d, hour_start)
  d
}

# ---- Models -----------------------------------------------------------------------------------

model_formula <- function(...) as.formula(paste(...))

fit_models <- function(d) {
  main <- d[(main)]
  instruments_by_year <- "i(year, wind_onshore_index) + i(year, wind_offshore_index) + i(year, solar_index)"
  instruments <- "wind_onshore_index + wind_offshore_index + solar_index"
  years <- sort(unique(main$year))
  by_year <- lapply(years, function(y) {
    feols(model_formula("price ~ load |", FIXED_EFFECTS, "| wind + solar ~", instruments),
      main[year == y],
      cluster = ~week
    )
  })
  names(by_year) <- years
  list(
    m1 = feols(price ~ wind + solar, main, cluster = ~week),
    m2 = feols(model_formula("price ~ wind + solar + load |", FIXED_EFFECTS), main, cluster = ~week),
    m3 = feols(model_formula("price ~ load |", FIXED_EFFECTS, "| wind + solar ~", instruments_by_year),
      main,
      cluster = ~week
    ),
    m4 = by_year,
    c2 = feols(
      model_formula(
        "price ~ load + wind_onshore_index + wind_offshore_index + solar_index +",
        "wind_onshore_lead + wind_offshore_lead + solar_lead |", FIXED_EFFECTS
      ),
      d[(placebo)],
      cluster = ~week
    ),
    c3 = feols(model_formula("price ~ wind_fc + solar_fc + load |", FIXED_EFFECTS), d[(forecast)], cluster = ~week)
  )
}

# Estimate, clustered standard error and 95% interval of one variable (IV models call it fit_<name>).
effect <- function(model, variable) {
  name <- if (paste0("fit_", variable) %in% names(coef(model))) paste0("fit_", variable) else variable
  interval <- confint(model, parm = name, level = 0.95)
  list(
    estimate = unname(coef(model)[name]),
    se = unname(se(model)[name]),
    low = unname(interval[[1]]),
    high = unname(interval[[2]])
  )
}

# First-stage Wald F statistic per instrumented variable, with the model's clustered errors.
first_stage_f <- function(model) {
  stats <- fitstat(model, ~ivwald1, simplify = FALSE)
  sapply(c("wind", "solar"), function(v) unname(stats[[paste0("ivwald1::", v)]]$stat))
}

# C2: weather a week later must not matter. Passes if each week-later coefficient is less than 10% of
# the same-hour one in absolute size.
placebo_check <- function(model) {
  same <- coef(model)[c("wind_onshore_index", "wind_offshore_index", "solar_index")]
  later <- coef(model)[c("wind_onshore_lead", "wind_offshore_lead", "solar_lead")]
  ratio <- abs(unname(later)) / abs(unname(same))
  names(ratio) <- names(same)
  list(
    ratio = as.list(round(ratio, 4)),
    joint_p = signif(wald(model, keep = "_lead$", print = FALSE)$p, 3),
    passed = all(ratio < 0.1)
  )
}

sha256 <- function(path) {
  tool <- if (nzchar(Sys.which("sha256sum"))) "sha256sum" else "shasum"
  args <- if (tool == "shasum") c("-a", "256", shQuote(path)) else shQuote(path)
  sub(" .*", "", system2(tool, args, stdout = TRUE))
}
