# Installs the R packages for the merit-order study, pinned to one CRAN snapshot so that
# everyone (and CI) gets the same versions. Run: Rscript analysis/merit_order/install.R
SNAPSHOT <- "https://packagemanager.posit.co/cran/2026-12-31"
PACKAGES <- c("data.table", "fixest", "jsonlite", "ggplot2", "testthat", "R.utils")

repos <- SNAPSHOT
if (Sys.info()[["sysname"]] == "Linux") {
  # Prebuilt Linux binaries of the same snapshot, so CI does not compile anything.
  release <- tryCatch(
    sub("^VERSION_CODENAME=", "", grep("^VERSION_CODENAME=", readLines("/etc/os-release"), value = TRUE)),
    error = function(e) character(0)
  )
  if (length(release) == 1) {
    repos <- sub("/cran/", paste0("/cran/__linux__/", release, "/"), SNAPSHOT)
    options(HTTPUserAgent = sprintf(
      "R/%s R (%s)", getRversion(),
      paste(getRversion(), R.version[["platform"]], R.version[["arch"]], R.version[["os"]])
    ))
  }
}

missing <- setdiff(PACKAGES, rownames(installed.packages()))
if (length(missing) > 0) {
  install.packages(missing, repos = repos, Ncpus = max(1, parallel::detectCores() - 1))
}
stopifnot(all(vapply(PACKAGES, requireNamespace, logical(1), quietly = TRUE)))
cat("R packages ready:", paste(PACKAGES, sapply(PACKAGES, function(p) format(packageVersion(p))), collapse = ", "), "\n")
