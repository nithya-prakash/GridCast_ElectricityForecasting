test_that("the study table uses GW, the Berlin window and the weather a week later", {
  inputs <- synthetic_inputs(days = 20)
  d <- study_table(inputs$smard, inputs$weather, window = as.Date(c("2020-01-02", "2020-01-15")))
  expect_equal(range(d$date), as.Date(c("2020-01-02", "2020-01-15")))
  expect_equal(nrow(d), 14 * 24)
  first <- inputs$smard[hour_start == d$hour_start[1]]
  expect_equal(d$wind[1], (first$wind_onshore + first$wind_offshore) / 1000)
  expect_equal(d$load[1], first$load_forecast / 1000)
  later <- inputs$weather[hour_start == d$hour_start[1] + 168 * 3600]
  expect_equal(d$solar_lead[1], later$solar_index)
  # the weather ends on 19 January, so the last days have no week-later weather
  expect_true(all(d$main))
  expect_equal(sum(!d$placebo), sum(d$hour_start + 168 * 3600 > max(inputs$weather$hour_start)))
})

test_that("an hour with a missing value is flagged, not guessed", {
  inputs <- synthetic_inputs(days = 20)
  inputs$smard[100, price := NA]
  inputs$smard[200, wind_offshore_forecast := NA]
  d <- study_table(inputs$smard, inputs$weather, window = as.Date(c("2020-01-01", "2020-01-10")))
  expect_false(d[hour_start == inputs$smard$hour_start[100]]$main)
  expect_true(d[hour_start == inputs$smard$hour_start[200]]$main)
  expect_false(d[hour_start == inputs$smard$hour_start[200]]$forecast)
})

test_that("temperature bands are 2 degrees wide and clipped to -10 and 34", {
  inputs <- synthetic_inputs(days = 3)
  inputs$weather$temperature[1:6] <- c(-25, -9.5, 0.5, 1.99, 33.9, 41)
  d <- study_table(inputs$smard, inputs$weather, window = as.Date(c("2019-12-31", "2020-01-03")))
  expect_equal(d$temp_band[1:6], c(-10, -10, 0, 0, 32, 34))
})
