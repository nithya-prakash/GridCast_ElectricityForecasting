test_that("the power curve is 0 below cut-in, 1 from rated to cut-out, 0 above", {
  expect_equal(power_curve(c(0, 2.9, 3, 12, 20, 25, 25.1, NA)), c(0, 0, 0, 1, 1, 1, 0, NA))
  expect_equal(power_curve(7.5), (7.5^3 - 27) / (12^3 - 27))
  expect_true(all(diff(power_curve(seq(3, 12, by = 0.5))) > 0))
})

test_that("an hour takes radiation from its end and averages wind and temperature", {
  raw <- data.table(
    point = "a",
    time = as.POSIXct(c("2020-06-01 10:00", "2020-06-01 11:00", "2020-06-01 13:00"), tz = "UTC"),
    wind_speed_100m = c(12, 30, 5),
    shortwave_radiation = c(100, 500, 800),
    temperature_2m = c(10, 14, 20)
  )
  h <- point_hours(raw)
  expect_equal(nrow(h), 1) # 11:00 has no 12:00 value, and 13:00 is the last one
  expect_equal(h$hour_start, as.POSIXct("2020-06-01 10:00", tz = "UTC"))
  expect_equal(h$radiation, 0.5)
  expect_equal(h$temperature, 12)
  expect_equal(h$wind_power, 0.5) # rated at 12 m/s, cut out at 30 m/s
})

one_hour <- function() {
  POINTS[, .(
    time = as.POSIXct(c("2020-06-01 10:00", "2020-06-01 11:00"), tz = "UTC"),
    wind_speed_100m = 12, shortwave_radiation = 400, temperature_2m = 10
  ), by = point]
}

test_that("each index averages its own points", {
  raw <- one_hour()
  raw[point == "berlin", temperature_2m := 24]
  raw[point == "german_bight", wind_speed_100m := 0]
  idx <- weather_indices(raw)
  expect_equal(nrow(idx), 1)
  expect_equal(idx$wind_onshore_index, 1)
  expect_equal(idx$wind_offshore_index, 0.5)
  expect_equal(idx$solar_index, 0.4)
  expect_equal(idx$temperature, 12) # (6 x 10 + 24) / 7
})

test_that("an index is missing if one of its points is missing", {
  raw <- one_hour()
  raw[point == "baltic_sea", wind_speed_100m := NA]
  idx <- weather_indices(raw[point != "munich"])
  expect_true(is.na(idx$wind_offshore_index))
  expect_true(is.na(idx$solar_index))
  expect_true(is.na(idx$temperature))
  expect_equal(idx$wind_onshore_index, 1)
})
