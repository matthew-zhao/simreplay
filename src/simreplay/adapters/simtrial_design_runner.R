suppressPackageStartupMessages({
  library(jsonlite)
  library(simtrial)
  library(survival)
})

expected_version <- "1.0.2"
actual_version <- as.character(utils::packageVersion("simtrial"))
if (!identical(actual_version, expected_version)) {
  stop(sprintf("simtrial version mismatch: expected %s, got %s", expected_version, actual_version))
}

request_text <- paste(readLines(file("stdin"), warn = FALSE), collapse = "\n")
request <- jsonlite::fromJSON(request_text, simplifyVector = FALSE)
payload <- request$payload

runner_path <- "/opt/simreplay/simtrial_design_runner.R"
runner_checksum <- system2("sha256sum", runner_path, stdout = TRUE, stderr = TRUE)
runner_status <- attr(runner_checksum, "status")
if (!is.null(runner_status) && runner_status != 0) {
  stop("could not fingerprint the containerized clinical design runner")
}
actual_runner_sha256 <- strsplit(runner_checksum[[1]], "[[:space:]]+")[[1]][[1]]
if (!identical(actual_runner_sha256, request$adapter_runner_sha256)) {
  stop("containerized clinical design runner does not match the host adapter")
}

margin_analysis <- function(data, null_hazard_ratio) {
  if (nrow(data) == 0) {
    return(list(status = "insufficient_information", benefit_z = NULL))
  }
  data$treatment <- factor(
    as.character(data$treatment),
    levels = c("control", "experimental")
  )
  if (sum(data$event) == 0 || length(unique(data$treatment[!is.na(data$treatment)])) < 2) {
    return(list(status = "insufficient_information", benefit_z = NULL))
  }
  fit <- tryCatch(
    survival::coxph(
      survival::Surv(tte, event) ~ treatment + strata(stratum),
      data = data,
      ties = "efron"
    ),
    error = function(error) error
  )
  if (inherits(fit, "error")) {
    return(list(status = "insufficient_information", benefit_z = NULL))
  }
  beta_hat <- unname(stats::coef(fit)[[1]])
  standard_error <- sqrt(unname(stats::vcov(fit)[1, 1]))
  if (!is.finite(beta_hat) || !is.finite(standard_error) || standard_error <= 0) {
    return(list(status = "insufficient_information", benefit_z = NULL))
  }
  benefit_z <- (log(null_hazard_ratio) - beta_hat) / standard_error
  if (!is.finite(benefit_z)) {
    return(list(status = "insufficient_information", benefit_z = NULL))
  }
  list(status = "estimable", benefit_z = as.numeric(benefit_z))
}

# Regression guard for treatment coding and the benefit sign convention.
known_benefit <- data.frame(
  tte = c(1, 2, 3, 6, 4, 5, 7, 8),
  event = rep(1L, 8),
  treatment = c(rep("control", 4), rep("experimental", 4)),
  stratum = rep("All", 8),
  stringsAsFactors = FALSE
)
known_analysis <- margin_analysis(known_benefit, 1.0)
if (!identical(known_analysis$status, "estimable") || known_analysis$benefit_z <= 0) {
  stop("clinical Cox-margin benefit sign regression failed")
}

make_latent <- function(scenario, seed) {
  RNGkind(kind = "L'Ecuyer-CMRG", normal.kind = "Inversion", sample.kind = "Rejection")
  set.seed(as.integer(seed))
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
    n = as.integer(scenario$max_subject_count),
    stratum = strata,
    block = unlist(scenario$randomization_block, use.names = FALSE),
    enroll_rate = enrollment,
    fail_rate = rates$fail_rate,
    dropout_rate = rates$dropout_rate
  )
  if (!is.null(scenario$maximum_followup_per_subject)) {
    administrative_date <- latent$enroll_time + as.numeric(scenario$maximum_followup_per_subject)
    administratively_censored <- latent$cte > administrative_date
    latent$cte[administratively_censored] <- administrative_date[administratively_censored]
    latent$fail[administratively_censored] <- 0L
  }
  latent
}

evaluate_replication <- function(replication, scenario, action, null_hazard_ratio) {
  # The complete maximum-N trajectory is generated before any action field is applied.
  latent_max <- make_latent(scenario, replication$r_seed)
  selected <- latent_max[seq_len(as.integer(action$maximum_enrollment)), ]
  observed_event_dates <- sort(selected$cte[selected$fail == 1])
  administrative_cap <- as.numeric(action$administrative_duration)
  final_look <- action$analyses[[length(action$analyses)]]

  outcome <- NULL
  for (look_index in seq_along(action$analyses)) {
    look <- action$analyses[[look_index]]
    event_target <- as.integer(look$event_count)
    target_reached <- length(observed_event_dates) >= event_target
    event_date <- if (target_reached) observed_event_dates[[event_target]] else Inf
    if (target_reached && event_date <= administrative_cap) {
      cut <- simtrial::cut_data_by_date(selected, cut_date = event_date)
      analysis <- margin_analysis(cut, null_hazard_ratio)
      z <- analysis$benefit_z
      if (!is.null(z) && z >= as.numeric(look$efficacy_z)) {
        outcome <- list(
          success = TRUE,
          stop_reason = "efficacy",
          stop_look_index = look_index - 1L,
          enrolled = nrow(cut),
          events = sum(cut$event),
          duration = as.numeric(event_date),
          benefit_z = z
        )
        break
      }
      if (
        look_index < length(action$analyses) &&
        !is.null(look$futility_z) &&
        !is.null(z) &&
        z <= as.numeric(look$futility_z)
      ) {
        outcome <- list(
          success = FALSE,
          stop_reason = "futility",
          stop_look_index = look_index - 1L,
          enrolled = nrow(cut),
          events = sum(cut$event),
          duration = as.numeric(event_date),
          benefit_z = z
        )
        break
      }
      if (look_index == length(action$analyses)) {
        outcome <- list(
          success = FALSE,
          stop_reason = if (is.null(z)) "insufficient_information" else "final_failure",
          stop_look_index = look_index - 1L,
          enrolled = nrow(cut),
          events = sum(cut$event),
          duration = as.numeric(event_date),
          benefit_z = z
        )
        break
      }
      next
    }

    cap_cut <- tryCatch(
      simtrial::cut_data_by_date(selected, cut_date = administrative_cap),
      error = function(error) NULL
    )
    if (is.null(cap_cut)) {
      cap_cut <- data.frame(
        tte = numeric(0),
        event = integer(0),
        stratum = character(0),
        treatment = character(0)
      )
    }
    cap_analysis <- margin_analysis(cap_cut, null_hazard_ratio)
    cap_z <- cap_analysis$benefit_z
    cap_success <- !is.null(cap_z) && cap_z >= as.numeric(final_look$efficacy_z)
    outcome <- list(
      success = cap_success,
      stop_reason = if (cap_success) {
        "efficacy"
      } else if (is.null(cap_z)) {
        "insufficient_information"
      } else {
        "administrative_failure"
      },
      stop_look_index = length(action$analyses) - 1L,
      enrolled = nrow(cap_cut),
      events = sum(cap_cut$event),
      duration = administrative_cap,
      benefit_z = cap_z
    )
    break
  }
  c(
    list(
      replication_id = replication$replication_id,
      scenario_id = scenario$scenario_id,
      bank_kind = scenario$bank_kind
    ),
    outcome
  )
}

scenario_ids <- vapply(payload$bank$scenarios, function(x) x$scenario_id, character(1))
scenario_map <- stats::setNames(payload$bank$scenarios, scenario_ids)
outcomes <- lapply(payload$bank$replications, function(replication) {
  scenario <- scenario_map[[replication$scenario_id]]
  evaluate_replication(
    replication,
    scenario,
    payload$action,
    as.numeric(payload$null_hazard_ratio)
  )
})

output <- list(
  schema_version = "simreplay.clinical-design-engine-output.v0.1",
  package_version = actual_version,
  runner_version = "0.1.1",
  payload_sha256 = request$payload_sha256,
  benefit_sign_convention = "positive_favors_experimental",
  outcomes = outcomes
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
