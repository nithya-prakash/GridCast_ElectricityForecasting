test_that("Easter Sunday matches the known dates", {
  expect_equal(
    easter(2019:2026),
    as.Date(c(
      "2019-04-21", "2020-04-12", "2021-04-04", "2022-04-17",
      "2023-04-09", "2024-03-31", "2025-04-20", "2026-04-05"
    ))
  )
})

test_that("there are nine national holidays a year, including the movable ones", {
  expect_length(holidays_de(2019:2026), 72)
  expect_true(all(as.Date(c("2024-03-29", "2024-04-01", "2024-05-09", "2024-05-20")) %in% holidays_de(2024)))
})

test_that("a holiday comes before the year-end days and the weekday", {
  dates <- as.Date(c("2024-12-25", "2024-12-24", "2024-12-23", "2022-12-24", "2026-04-06", "2025-12-31"))
  expect_equal(day_type(dates), c("holiday", "year_end", "monday", "year_end", "holiday", "year_end"))
})

test_that("the spring clock change gives a 23-hour Berlin day without 2 am", {
  d <- data.table(hour_start = seq(as.POSIXct("2019-03-30 23:00", tz = "UTC"), by = 3600, length.out = 23))
  add_calendar(d)
  expect_true(all(d$date == as.Date("2019-03-31")))
  expect_equal(d$hour, c(0, 1, 3:23))
})

test_that("the autumn clock change gives a 25-hour Berlin day with 2 am twice", {
  d <- data.table(hour_start = seq(as.POSIXct("2019-10-26 21:00", tz = "UTC"), by = 3600, length.out = 27))
  add_calendar(d)
  expect_equal(d$date, as.Date(c("2019-10-26", rep("2019-10-27", 25), "2019-10-28")))
  expect_equal(d$hour[2:26], c(0, 1, 2, 2, 3:23))
})

test_that("ISO weeks and years follow Berlin time", {
  d <- data.table(hour_start = as.POSIXct(c("2021-01-03 22:30", "2021-01-03 23:30", "2020-12-31 23:30"), tz = "UTC"))
  add_calendar(d)
  expect_equal(d$week, c("2020-W53", "2021-W01", "2020-W53"))
  expect_equal(d$year, c(2021L, 2021L, 2021L))
})
