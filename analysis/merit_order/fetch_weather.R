# Downloads hourly ERA5 weather for the 14 points in docs/merit-order-plan.md from the Open-Meteo
# archive API and writes the national weather indices to analysis/merit_order/era5_weather.csv.gz.
# The raw answers stay in data/merit_order/era5/ (not in git), so a second run downloads nothing.
#
# Weather data: Copernicus ERA5 (Hersbach et al. 2023) via Open-Meteo.com, CC BY 4.0.
# Run from the repository root: Rscript analysis/merit_order/fetch_weather.R
source("analysis/merit_order/functions.R")

START <- "2018-12-31" # one day early, for the first Berlin hours of 1 January 2019
END <- "2026-12-08" # the window ends on 30 November; the placebo needs the weather a week later
API <- "https://archive-api.open-meteo.com/v1/archive"
RAW <- "data/merit_order/era5"
OUT <- "analysis/merit_order/era5_weather.csv.gz"
POINTS_OUT <- "analysis/merit_order/era5_points.csv"

fetch_point <- function(p) {
  path <- file.path(RAW, paste0(p$point, ".json"))
  if (!file.exists(path)) {
    url <- sprintf(
      paste0(
        "%s?latitude=%.2f&longitude=%.2f&start_date=%s&end_date=%s",
        "&hourly=wind_speed_100m,shortwave_radiation,temperature_2m&wind_speed_unit=ms&models=era5&timezone=GMT"
      ),
      API, p$lat, p$lon, START, END
    )
    for (attempt in 1:4) {
      ok <- tryCatch(
        {
          download.file(url, path, quiet = TRUE, mode = "wb")
          TRUE
        },
        error = function(e) {
          message(p$point, ": ", conditionMessage(e))
          FALSE
        }
      )
      if (ok) break
      unlink(path)
      Sys.sleep(60 * attempt)
    }
    if (!ok) stop("could not download ", p$point)
    # Years of hourly data count as many API calls, so wait to stay well under the free limits.
    Sys.sleep(30)
  }
  answer <- jsonlite::fromJSON(path)
  list(
    grid = data.table(
      point = p$point, role = p$role, lat = p$lat, lon = p$lon,
      grid_lat = answer$latitude, grid_lon = answer$longitude
    ),
    hours = data.table(
      point = p$point,
      time = parse_utc(answer$hourly$time),
      wind_speed_100m = as.numeric(answer$hourly$wind_speed_100m),
      shortwave_radiation = as.numeric(answer$hourly$shortwave_radiation),
      temperature_2m = as.numeric(answer$hourly$temperature_2m)
    )
  )
}

dir.create(RAW, recursive = TRUE, showWarnings = FALSE)
points <- lapply(seq_len(nrow(POINTS)), function(i) {
  cat(sprintf("%2d/%d %s\n", i, nrow(POINTS), POINTS$point[i]))
  fetch_point(POINTS[i])
})
raw <- rbindlist(lapply(points, `[[`, "hours"))
expected <- as.integer(as.Date(END) - as.Date(START) + 1) * 24L
counts <- raw[, .(hours = .N, missing = sum(is.na(wind_speed_100m) | is.na(shortwave_radiation) | is.na(temperature_2m))),
  by = point
]
print(counts)
if (any(counts$hours != expected)) stop("a point does not have ", expected, " hours")

indices <- weather_indices(raw)
out <- indices[, .(
  hour_start_utc = format(hour_start, "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
  wind_onshore_index = round(wind_onshore_index, 4),
  wind_offshore_index = round(wind_offshore_index, 4),
  solar_index = round(solar_index, 4),
  temperature = round(temperature, 2)
)]
# fwrite can only compress if data.table was built with zlib, so compress with R.utils instead.
csv <- sub("\\.gz$", "", OUT)
fwrite(out, csv)
R.utils::gzip(csv, destname = OUT, overwrite = TRUE)
fwrite(rbindlist(lapply(points, `[[`, "grid")), POINTS_OUT)
cat(nrow(out), "hours written to", OUT, "\n")
print(summary(indices[, -"hour_start"]))
