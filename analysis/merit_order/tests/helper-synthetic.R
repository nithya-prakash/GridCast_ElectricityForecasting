source(file.path("..", "functions.R"))

TRUE_WIND <- -2
TRUE_SOLAR <- -1.5

# Two years of made-up hours with a known answer: the price falls by 2 EUR/MWh per GW of wind and by
# 1.5 per GW of solar. Output also moves with the same shock as the price (as when plants are cut back
# at low prices), so a plain regression is biased, and only the weather instruments recover the truth.
synthetic_inputs <- function(seed = 1, start = "2020-01-01", days = 731) {
  set.seed(seed)
  hours <- seq(as.POSIXct(start, tz = "UTC"), by = 3600, length.out = days * 24)
  n <- length(hours)
  local <- as.POSIXlt(hours, tz = BERLIN)
  ar <- function(rho, sd) as.numeric(stats::filter(rnorm(n, sd = sd), rho, method = "recursive"))
  onshore <- plogis(ar(0.97, 0.25))
  offshore <- plogis(ar(0.97, 0.3) + 0.5)
  daylight <- pmax(0, sin(pi * (local$hour - 5) / 14)) * (0.6 + 0.4 * sin(2 * pi * (local$yday - 80) / 365))
  sun <- daylight * plogis(ar(0.9, 0.5) + 1)
  temperature <- 10 + 8 * sin(2 * pi * (local$yday - 110) / 365) + ar(0.95, 0.5)
  shock <- ar(0.8, 6)
  capacity <- ifelse(local$year == min(local$year), 1, 1.2)
  wind_planned <- capacity * (40 * onshore + 7 * offshore)
  solar_planned <- capacity * 50 * sun
  wind <- wind_planned + 0.25 * shock + rnorm(n, sd = 1)
  solar <- solar_planned + 0.15 * shock + rnorm(n, sd = 0.5)
  load <- 55 + 8 * sin(pi * (local$hour - 6) / 12) - 0.3 * temperature + rnorm(n, sd = 1)
  price <- 60 + load + TRUE_WIND * wind + TRUE_SOLAR * solar + shock + rnorm(n, sd = 3)
  smard <- data.table(
    hour_start = hours,
    price = price,
    load_forecast = 1000 * load,
    wind_onshore = 800 * wind,
    wind_offshore = 200 * wind,
    solar = 1000 * solar,
    wind_onshore_forecast = 800 * (wind_planned + rnorm(n, sd = 1)),
    wind_offshore_forecast = 200 * (wind_planned + rnorm(n, sd = 1)),
    solar_forecast = 1000 * (solar_planned + rnorm(n, sd = 0.5))
  )
  weather <- data.table(
    hour_start = hours,
    wind_onshore_index = onshore,
    wind_offshore_index = offshore,
    solar_index = sun,
    temperature = temperature
  )
  list(smard = smard, weather = weather)
}

synthetic_study <- function(seed = 1) {
  inputs <- synthetic_inputs(seed)
  study_table(inputs$smard, inputs$weather, window = as.Date(c("2020-01-01", "2021-12-31")))
}
