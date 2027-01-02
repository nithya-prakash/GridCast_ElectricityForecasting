d <- synthetic_study()
m <- fit_models(d)

test_that("the weather instruments recover the true effects", {
  wind <- effect(m$m3, "wind")
  solar <- effect(m$m3, "solar")
  expect_lt(abs(wind$estimate - TRUE_WIND), 0.1)
  expect_lt(abs(solar$estimate - TRUE_SOLAR), 0.1)
  expect_true(wind$low < TRUE_WIND && TRUE_WIND < wind$high)
  expect_true(solar$low < TRUE_SOLAR && TRUE_SOLAR < solar$high)
})

test_that("the plain regression is biased when output moves with the price", {
  expect_gt(abs(effect(m$m2, "wind")$estimate - TRUE_WIND), 0.2)
  expect_gt(abs(effect(m$m2, "solar")$estimate - TRUE_SOLAR), 0.2)
})

test_that("forecasts that don't react to the price give the true effects too", {
  expect_lt(abs(effect(m$c3, "wind_fc")$estimate - TRUE_WIND), 0.1)
  expect_lt(abs(effect(m$c3, "solar_fc")$estimate - TRUE_SOLAR), 0.1)
})

test_that("each year gets its own model with strong instruments", {
  expect_equal(names(m$m4), c("2020", "2021"))
  for (year_model in m$m4) {
    expect_lt(abs(effect(year_model, "wind")$estimate - TRUE_WIND), 0.15)
    expect_true(all(first_stage_f(year_model) > 10))
  }
  expect_true(all(first_stage_f(m$m3) > 10))
})

test_that("the placebo passes when next week's weather doesn't matter", {
  expect_true(placebo_check(m$c2)$passed)
})

test_that("the placebo fails when next week's weather seems to matter", {
  inputs <- synthetic_inputs()
  later <- inputs$weather[, .(hour_start = hour_start - 168 * 3600, fake = solar_index)]
  inputs$smard <- merge(inputs$smard, later, by = "hour_start", all.x = TRUE)
  inputs$smard[!is.na(fake), price := price - 40 * fake][, fake := NULL]
  faked <- study_table(inputs$smard, inputs$weather, window = as.Date(c("2020-01-01", "2021-12-31")))
  expect_false(placebo_check(fit_models(faked)$c2)$passed)
})
