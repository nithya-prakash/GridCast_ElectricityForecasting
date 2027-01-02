test_that("the plan has not changed since it was frozen", {
  expect_equal(sha256(file.path("..", "..", "..", "docs", "merit-order-plan.md")), readLines(file.path("..", "plan.sha256")))
})

test_that("the committed weather covers every hour the study needs, without gaps", {
  w <- read_weather(file.path("..", "era5_weather.csv.gz"))
  first <- as.POSIXct(paste(WINDOW[1] - 1, "23:00"), tz = "UTC") # Berlin midnight, 1 January 2019
  last <- as.POSIXct(paste(WINDOW[2], "22:00"), tz = "UTC") + LEAD_HOURS * 3600
  needed <- seq(first, last, by = 3600)
  expect_true(all(needed %in% w$hour_start))
  expect_false(anyNA(w[hour_start %in% needed]))
  expect_equal(anyDuplicated(w$hour_start), 0L)
  expect_true(all(w$wind_onshore_index >= 0 & w$wind_onshore_index <= 1))
  expect_true(all(w$solar_index >= 0 & w$solar_index < 1.2))
})
