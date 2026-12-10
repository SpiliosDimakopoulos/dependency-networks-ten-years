#!/bin/bash
# Unit test of the cost-cut logic of run_r2.sh (r2_cost.sh) with fake estimates. usage: bash tests/r2_cost_test.sh
set -u
cd "$(dirname "$0")/.."
. ./r2_cost.sh
fail=0
check() {  # check <name> <expected output (lines joined by |)> <elapsed> <per eco s> "<left>" [<later mandatory s> [<break saved>]]
  local got; got=$(cost_plan "$3" "$4" "$5" "${6:-0}" "${7:-0}" | tr '
' '|')
  if [ "$got" = "$2" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2' got '$got'"; fail=1; fi
}
unset R2_EUR_PER_HOUR; export R2_MAX_HOURS=12
H=3600
check "fits: nothing is cut"                  "PROJECTED $((8*H))|"                        $((2*H)) $((2*H)) "cargo rubygems packagist"
check "over by one ecosystem: Packagist only" "CUT packagist|PROJECTED $((11*H))|"         $((7*H)) $((2*H)) "cargo rubygems packagist"
check "still over: Packagist then RubyGems"   "CUT packagist|CUT rubygems|PROJECTED $((10*H))|" $((6*H)) $((4*H)) "cargo rubygems packagist"
check "RubyGems resolver was never planned"   "CUT packagist|PROJECTED $((11*H))|"         $((9*H)) $((2*H)) "cargo packagist"
check "everything cut: break test 9,999 -> 1,999" "CUT packagist|CUT rubygems|CUT break-b 1999|PROJECTED $((11*H))|" $((11*H)) $((2*H)) "cargo rubygems packagist" 0 $((2*H))
# the later mandatory stages count (finding 10): 4 h elapsed + 2 x 1 h resolvers + 5 h later = 11 h fits; 7 h later = 13 h does not
check "later stages fit"                      "PROJECTED $((11*H))|"                       $((4*H)) $((1*H)) "cargo rubygems" $((5*H))
check "later stages push it over: Packagist/RubyGems resolvers are cut first" "CUT rubygems|PROJECTED $((12*H))|" $((4*H)) $((1*H)) "cargo rubygems" $((7*H))
check "break test saving is applied after the resolvers" "CUT packagist|CUT rubygems|CUT break-b 1999|PROJECTED $((11*H))|" $((5*H)) $((2*H)) "cargo rubygems packagist" $((6*H)) $((2*H))
check "still over after all cuts: explicit line" "CUT packagist|CUT rubygems|CUT break-b 1999|PROJECTED $((14*H))|OVER BUDGET after all cuts: projected 14.00 h, 0.00 EUR (limits 12 h, 10 EUR; rate 0 EUR/h)|" $((5*H)) $((2*H)) "cargo rubygems packagist" $((8*H)) $((1*H))
check "over only because of later stages, nothing left to cut but the break test" "CUT break-b 1999|PROJECTED $((11*H))|" $((3*H)) $((2*H)) "cargo" $((10*H)) $((4*H))
# EUR rule: 10 EUR at 2 EUR/h = 5 h
export R2_EUR_PER_HOUR=2 R2_MAX_EUR=10
check "EUR cap binds before the hour cap"     "CUT packagist|PROJECTED $((5*H))|"          $((3*H)) $((1*H)) "cargo rubygems packagist"
check "EUR cap: over after all cuts says so"  "CUT break-b 1999|PROJECTED $((8*H))|OVER BUDGET after all cuts: projected 8.00 h, 16.00 EUR (limits 12 h, 10 EUR; rate 2 EUR/h)|" $((3*H)) $((1*H)) "cargo" $((5*H)) $((1*H))
unset R2_EUR_PER_HOUR
# the stated estimates of the later stages and of the break-test saving
unset R2_E2_BUDGET_S R2_E2_JOBS R2_BREAK_B R2_EST_CONTAINER_S R2_EST_BREAK_S R2_EST_RESULTS_S R2_EST_EXPORT_S R2_EST_REGCHECK_S
[ "$(later_stages)" = "39780" ] && echo "ok   later_stages defaults (V8 constants; E2: small batches of 3, rubygems 40 fields, then npm alone with 16)" || { echo "FAIL later_stages defaults: $(later_stages)"; fail=1; }
[ "$(break_saving)" = "$((2 * 4320))" ] && echo "ok   break_saving at 9,999 replicates" || { echo "FAIL break_saving: $(break_saving)"; fail=1; }
R2_BREAK_B=1999; [ "$(break_saving)" = 0 ] && [ "$(later_stages)" = "31139" ] && echo "ok   already at 1,999: no saving, shorter break test" || { echo "FAIL at 1,999: $(break_saving) $(later_stages)"; fail=1; }
unset R2_BREAK_B
R2_E2_BUDGET_S=60 R2_E2_JOBS=5 R2_EST_EXPORT_S=0; [ "$(later_stages)" = "30360" ] && echo "ok   env overrides" || { echo "FAIL overrides: $(later_stages)"; fail=1; }
unset R2_E2_BUDGET_S R2_EST_EXPORT_S
R2_E2_JOBS=1; [ "$(later_stages)" = 44340 ] && echo "ok   one E2 job at a time is costed serially" || { echo "FAIL jobs=1: $(later_stages)"; fail=1; }
for bad in 0 abc -2 "" 007; do R2_E2_JOBS=$bad; [ "$(e2_jobs)" = 3 ] && [ "$(later_stages)" = 39780 ] && echo "ok   R2_E2_JOBS='$bad' falls back to 3 (no hang)" || { echo "FAIL R2_E2_JOBS='$bad': $(e2_jobs)"; fail=1; }; done
R2_E2_JOBS=6; [ "$(e2_jobs)" = 6 ] && echo "ok   R2_E2_JOBS=6 accepted" || { echo "FAIL jobs=6"; fail=1; }
unset R2_E2_JOBS
R2_EST_E2_RESTARTS=0; [ "$(later_stages)" = 37800 ] && echo "ok   no restarts: one initialization and grace per ecosystem" || { echo "FAIL restarts=0: $(later_stages)"; fail=1; }
R2_EST_E2_RESTARTS=2; [ "$(later_stages)" = 41760 ] && echo "ok   two restarts per ecosystem add one more initialization + grace each" || { echo "FAIL restarts=2: $(later_stages)"; fail=1; }
unset R2_EST_E2_RESTARTS
R2_E2_GRACE_S=0; [ "$(later_stages)" = 39420 ] && echo "ok   grace 0 lowers the estimate" || { echo "FAIL grace=0: $(later_stages)"; fail=1; }
unset R2_E2_GRACE_S
grep -q -- '--grace-s "${R2_E2_GRACE_S:-60}"' "$(dirname "$0")/../run_r2.sh" && echo "ok   run_r2.sh passes the costed grace to tie-search" || { echo "FAIL run_r2.sh grace not passed"; fail=1; }
# the over_budget predicate itself
over_budget $((13*H)) && echo "ok   over_budget 13 h" || { echo "FAIL over_budget 13 h"; fail=1; }
over_budget $((12*H)) && { echo "FAIL over_budget 12 h is not over"; fail=1; } || echo "ok   over_budget 12 h is not over"
echo "fail=$fail"; exit $fail
