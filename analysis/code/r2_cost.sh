# Cost rule of run_r2.sh (PLAN "R2 execution"), sourced by run_r2.sh and tests/r2_cost_test.sh.
# After the first timed ecosystem the projection is made; when it passes R2_MAX_HOURS (12) or, with R2_EUR_PER_HOUR set,
# R2_MAX_EUR (10), cut in the plan's order, one step at a time until the projection fits: the Packagist resolver, the
# RubyGems resolver, the break-test replicates 9,999 -> 1,999.
over_budget() {  # over_budget <projected total seconds>  -> exit 0 when above R2_MAX_HOURS or R2_MAX_EUR
  awk -v p="$1" -v h="${R2_MAX_HOURS:-12}" -v r="${R2_EUR_PER_HOUR:-0}" -v m="${R2_MAX_EUR:-10}" 'BEGIN{ exit !((p/3600 > h) || (r > 0 && p/3600*r > m)) }'
}
cost_plan() {  # cost_plan <elapsed s> <seconds per resolved ecosystem> "<ecosystems still to resolve>" [<seconds of the later
  #   mandatory stages>] [<break test seconds saved by 9,999 -> 1,999>]
  # projection = elapsed + resolver time still to come + the later mandatory stages (container runs, E2/E3, results incl. the break
  # test at the current replicate count, export). Prints one line per decision ("CUT <ecosystem>", "CUT break-b 1999"), the
  # recomputed "PROJECTED <s>" after the cuts, and "OVER BUDGET after all cuts: ..." when the projection still passes the limit.
  local el=$1 per=$2 left=$3 later=${4:-0} brk=${5:-0} proj n e
  n=$(echo $left | wc -w)
  proj=$(awk -v e="$el" -v p="$per" -v n="$n" -v l="$later" 'BEGIN{ printf "%d", e + p * n + l }')
  for e in packagist rubygems; do
    if over_budget "$proj" && echo " $left " | grep -q " $e "; then
      echo "CUT $e"
      left=$(echo " $left " | sed "s/ $e / /"); n=$(echo $left | wc -w)
      proj=$(awk -v e="$el" -v p="$per" -v n="$n" -v l="$later" 'BEGIN{ printf "%d", e + p * n + l }')   # recomputed after each cut
    fi
  done
  if over_budget "$proj"; then
    proj=$(awk -v p="$proj" -v b="$brk" 'BEGIN{ printf "%d", p - b }')
    echo "CUT break-b 1999"
  fi
  echo "PROJECTED $proj"
  if over_budget "$proj"; then
    awk -v p="$proj" -v h="${R2_MAX_HOURS:-12}" -v r="${R2_EUR_PER_HOUR:-0}" -v m="${R2_MAX_EUR:-10}" 'BEGIN{
      printf "OVER BUDGET after all cuts: projected %.2f h, %.2f EUR (limits %s h, %s EUR; rate %s EUR/h)\n", p/3600, p/3600*r, h, m, r }'
  fi
}
# The break test and results_r2 run TWICE (step 7 and the rebuild's `recompute` in step 8, same --break-b), and `recompute` reruns
# analyze.py s2xo/s2xro (R2_EST_RECOMPUTE_S, 2 x 15 min, V8): both runs are in later_stages and the 9,999 -> 1,999 saving counts twice.
e2_jobs() {  # e2_jobs -> R2_E2_JOBS when it is a positive integer, else 3 (0 or garbage would hang the launch throttle)
  case "${R2_E2_JOBS:-3}" in ''|*[!0-9]*|0|0[0-9]*) echo 3 ;; *) echo "${R2_E2_JOBS:-3}" ;; esac
}
later_stages() {  # later_stages -> seconds of the mandatory stages after the resolver step, from stated estimates (checks/r2-stage0.md V8;
  # env overrides): container row-order runs 1.5 h; E2 as launched by run_r2.sh: the small ecosystems in launch order in batches of
  # e2_jobs (a batch lasts as long as its largest ecosystem), then npm ALONE; an ecosystem with fields costs one initialization
  # (R2_EST_E2_INIT_S, 600 s typical; the budget R2_E2_INIT_BUDGET_S is only the cap), one grace period, R2_EST_E2_RESTARTS
  # worker restarts after a killed field (default 1 per ecosystem; each costs one more initialization and grace) and its fields x
  # R2_E2_BUDGET_S. Fields per ecosystem: R2_E2_FIELDS, default the frozen R1 deviations (cargo 1, packagist 18, rubygems 40,
  # npm 16). R2 results with the break test at R2_BREAK_B replicates (1.5 h at 9,999, linear; plus bootstrap and coverage 0.5 h),
  # run twice (step 8 recompute) plus the s2xo/s2xro reruns, registry check 0.1 h, export and upload 1 h.
  awk -v c="${R2_EST_CONTAINER_S:-5400}" -v b="${R2_E2_BUDGET_S:-180}" -v g="${R2_E2_GRACE_S:-60}" -v r="${R2_EST_E2_RESTARTS:-1}" -v j="$(e2_jobs)"       -v ie="${R2_EST_E2_INIT_S:-600}" -v fl="${R2_E2_FIELDS:-cargo=1 packagist=18 rubygems=40 npm=16}" -v sm="${SMALL:-cargo cpan cran nuget packagist rubygems}"       -v bf="${R2_EST_BREAK_S:-5400}" -v bb="${R2_BREAK_B:-9999}" -v rs="${R2_EST_RESULTS_S:-1800}" -v ex="${R2_EST_EXPORT_S:-3600}"       -v rc="${R2_EST_REGCHECK_S:-360}" -v rc2="${R2_EST_RECOMPUTE_S:-1800}" 'function t(n) { return n > 0 ? (1 + r) * (ie + g) + n * b : 0 }
      BEGIN{ nf = split(fl, a, " "); for (i = 1; i <= nf; i++) { split(a[i], kv, "="); F[kv[1]] = kv[2] }
        ns = split(sm, S, " "); e2 = 0; mx = 0
        for (i = 1; i <= ns; i++) { v = t(F[S[i]]); if (v > mx) mx = v; if (i % j == 0 || i == ns) { e2 += mx; mx = 0 } }
        e2 += t(F["npm"])
        printf "%d", c + e2 + 2 * (bf * bb / 9999 + rs) + rc2 + ex + rc }'
}
break_saving() {  # break_saving -> seconds saved by running the break test with 1,999 instead of the current replicate count
  awk -v bf="${R2_EST_BREAK_S:-5400}" -v bb="${R2_BREAK_B:-9999}" 'BEGIN{ s = 2 * bf * (bb - 1999) / 9999; printf "%d", (s > 0 ? s : 0) }'
}
