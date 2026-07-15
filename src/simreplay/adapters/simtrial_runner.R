suppressPackageStartupMessages({
  library(jsonlite)
  library(simtrial)
})

expected_version <- "1.0.2"
actual_version <- as.character(utils::packageVersion("simtrial"))
if (!identical(actual_version, expected_version)) {
  stop(sprintf("simtrial version mismatch: expected %s, got %s", expected_version, actual_version))
}

request_text <- paste(readLines(file("stdin"), warn = FALSE), collapse = "\n")
request <- jsonlite::fromJSON(request_text, simplifyVector = FALSE)
scenario <- request$scenario
configuration <- request$configuration

runner_path <- "/opt/simreplay/simtrial_runner.R"
runner_checksum <- system2("sha256sum", runner_path, stdout = TRUE, stderr = TRUE)
runner_status <- attr(runner_checksum, "status")
if (!is.null(runner_status) && runner_status != 0) {
  stop("could not fingerprint the containerized adapter runner")
}
actual_runner_sha256 <- strsplit(runner_checksum[[1]], "[[:space:]]+")[[1]][[1]]
if (!identical(actual_runner_sha256, request$adapter_runner_sha256)) {
  stop("containerized adapter runner does not match the host adapter")
}

if (!identical(configuration$benefit_sign_convention, "positive_favors_experimental")) {
  stop("unsupported weighted-logrank sign convention")
}

RNGkind(
  kind = configuration$rng_kind,
  normal.kind = configuration$normal_kind,
  sample.kind = configuration$sample_kind
)
set.seed(as.integer(request$seed))

strata <- data.frame(
  stratum = vapply(scenario$strata, function(x) x$stratum, character(1)),
  p = vapply(scenario$strata, function(x) x$probability, numeric(1)),
  stringsAsFactors = FALSE
)
enrollment <- data.frame(
  duration = vapply(scenario$enrollment_periods, function(x) x$duration, numeric(1)),
  rate = vapply(scenario$enrollment_periods, function(x) x$rate, numeric(1))
)
simple_rates <- data.frame(
  stratum = vapply(scenario$failure_periods, function(x) x$stratum, character(1)),
  duration = vapply(scenario$failure_periods, function(x) x$duration, numeric(1)),
  fail_rate = vapply(scenario$failure_periods, function(x) x$control_hazard, numeric(1)),
  hr = vapply(scenario$failure_periods, function(x) x$hazard_ratio, numeric(1)),
  dropout_rate = vapply(scenario$failure_periods, function(x) x$dropout_hazard, numeric(1)),
  stringsAsFactors = FALSE
)
rates <- simtrial::to_sim_pw_surv(simple_rates)

latent <- simtrial::sim_pw_surv(
  n = as.integer(scenario$subject_count),
  stratum = strata,
  block = unlist(scenario$randomization_block, use.names = FALSE),
  enroll_rate = enrollment,
  fail_rate = rates$fail_rate,
  dropout_rate = rates$dropout_rate
)
visible <- simtrial::cut_data_by_date(latent, cut_date = scenario$interim_cut_date)
control_subjects <- sum(as.character(visible$treatment) == "control")
experimental_subjects <- sum(as.character(visible$treatment) == "experimental")
analysis <- NULL
insufficient_reason <- NULL
if (nrow(visible) == 0) {
  insufficient_reason <- "no_enrollment"
} else if (control_subjects == 0 || experimental_subjects == 0) {
  insufficient_reason <- "missing_treatment_arm"
} else if (sum(visible$event) == 0) {
  insufficient_reason <- "no_events"
} else {
  analysis_attempt <- tryCatch(
    simtrial::wlr(
      visible,
      weight = simtrial::fh(
        rho = configuration$weighted_logrank_rho,
        gamma = configuration$weighted_logrank_gamma
      )
    ),
    error = function(error) error
  )
  if (inherits(analysis_attempt, "error")) {
    insufficient_reason <- "analysis_error"
  } else {
    candidate_metrics <- c(
      analysis_attempt$z,
      analysis_attempt$estimate,
      analysis_attempt$se,
      analysis_attempt$info
    )
    if (any(!is.finite(candidate_metrics)) || analysis_attempt$se <= 0) {
      insufficient_reason <- "analysis_error"
    } else {
      analysis <- analysis_attempt
    }
  }
}

# simtrial 1.0.2 defines z = -estimate / se. Positive z therefore favors
# experimental treatment. This test prevents contradictory documentation from
# silently reversing SimReplay's reward semantics after an upgrade.
known_benefit <- data.frame(
  tte = 1:8,
  event = rep(1L, 8),
  treatment = c(rep("control", 4), rep("experimental", 4))
)
known_z <- simtrial::wlr(
  known_benefit,
  weight = simtrial::fh(rho = 0, gamma = 0),
  ratio = 1
)$z
if (!is.finite(known_z) || known_z <= 0) {
  stop("weighted-logrank benefit sign regression failed")
}

latent_rows <- lapply(seq_len(nrow(latent)), function(index) {
  row <- latent[index, ]
  list(
    stratum = as.character(row$stratum),
    enroll_time = as.numeric(row$enroll_time),
    treatment = as.character(row$treatment),
    fail_time = as.numeric(row$fail_time),
    dropout_time = if (is.finite(row$dropout_time)) as.numeric(row$dropout_time) else NULL,
    calendar_terminal_event = as.numeric(row$cte),
    failure_observed_first = as.integer(row$fail)
  )
})
visible_rows <- lapply(seq_len(nrow(visible)), function(index) {
  row <- visible[index, ]
  list(
    time_to_event = as.numeric(row$tte),
    event = as.integer(row$event),
    stratum = as.character(row$stratum),
    treatment = as.character(row$treatment)
  )
})

if (is.null(analysis)) {
  analysis_payload <- list(
    analysis_status = "insufficient_information",
    enrolled = nrow(visible),
    events = sum(visible$event),
    control_subjects = control_subjects,
    experimental_subjects = experimental_subjects,
    insufficient_reason = insufficient_reason,
    benefit_z = NULL,
    p_one_sided = NULL,
    estimate = NULL,
    standard_error = NULL,
    information = NULL
  )
} else {
  analysis_payload <- list(
    analysis_status = "estimable",
    enrolled = nrow(visible),
    events = sum(visible$event),
    control_subjects = control_subjects,
    experimental_subjects = experimental_subjects,
    insufficient_reason = NULL,
    benefit_z = as.numeric(analysis$z),
    p_one_sided = stats::pnorm(-as.numeric(analysis$z)),
    estimate = as.numeric(analysis$estimate),
    standard_error = as.numeric(analysis$se),
    information = as.numeric(analysis$info)
  )
}

output <- list(
  schema_version = "simreplay.simtrial.output.v0.1",
  package_version = actual_version,
  seed = as.integer(request$seed),
  benefit_sign_convention = "positive_favors_experimental",
  latent_subjects = latent_rows,
  visible_subjects = visible_rows,
  analysis = analysis_payload
)

cat(jsonlite::toJSON(
  output,
  auto_unbox = TRUE,
  dataframe = "rows",
  digits = 16,
  na = "null",
  null = "null",
  pretty = FALSE
))
