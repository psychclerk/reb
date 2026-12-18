Rebol [
    Title: "reb Performance Benchmark Suite"
]

; ==========================================================
; reb translation of the PyLua Performance Benchmark Suite
; ==========================================================
; Same eight kernels and the same run_benchmark harness as the
; PyLua original: empty loop, arithmetic, function call, list ops,
; dict ops, string building, math power and closures.
;
; reb dialect notes (vs the PyLua source):
;   - timing uses the python time module via import "time"
;   - PRINT (...) is print / prin (prin does not end the line)
;   - the color= keyword does not exist; output is plain text
;   - "Score for ${name}" interpolation becomes rejoin [...]
;   - reb function-body set-words are global (Rebol2 scoping), so
;     every test uses its own distinct counter names
;   - reb words are case-insensitive and hyphenated by convention
;
; Run:  python reb.py examples/benchmark-suite.reb

time-mod: import "time"

; ----------------------------------------------------------------
; Configuration
; ----------------------------------------------------------------

iterations: 500000

; ----------------------------------------------------------------
; Benchmark Runner
; ----------------------------------------------------------------

run-benchmark: func [name n fn] [
    prin rejoin ["Running: " name " "]
    start: time-mod/perf_counter
    fn n
    duration: time-mod/perf_counter - start
    print rejoin ["-> " form round (duration * 1000.0) " ms"]
    return duration
]

; ----------------------------------------------------------------
; Benchmark Tests
; ----------------------------------------------------------------

; 1. Empty Loop (tests raw loop overhead)
test-empty-loop: func [n] [
    loop n [
        ; empty
    ]
]

; 2. Arithmetic Operations (tests math operator evaluation)
test-arithmetic: func [n] [
    aa: 1
    bb: 2
    cc: 0
    loop n [
        cc: (aa + bb) * 2 - 1
    ]
]

; 3. Function Call Overhead (tests dispatch and environment creation)
dummy-func: func [x] [
    return x * 2
]

test-function-call: func [n] [
    res: 0
    repeat idx n [
        res: dummy-func idx
    ]
]

; 4. List Operations (tests block allocation, appending and iteration)
test-list-operations: func [n] [
    lst: copy []
    repeat idx n [
        append lst idx
    ]
    sum-val: 0
    foreach item lst [
        sum-val: sum-val + item
    ]
]

; 5. Dictionary Operations (tests hash map insertion and lookup)
test-dict-operations: func [n] [
    ; dicts are built from a flat key/value block, then queried with
    ; select (reb has no d["key"] = v assignment syntax)
    pairs: copy []
    repeat idx n [
        append pairs join "key_" idx
        append pairs idx
    ]
    dd: dict pairs
    val: 0
    repeat idx n [
        val: select dd join "key_" idx
    ]
]

; 6. String Building (tests string allocation and joining; the PyLua
;    original interpolated "Score for ${name} is ${score}")
test-string-interp: func [n] [
    who: "reb"
    score: 100
    loop n [
        msg: rejoin ["Score for " who " is " score]
    ]
]

; 7. Math Power (tests the ** operator)
test-math-power: func [n] [
    res: 0
    loop n [
        res: 2 ** 8
    ]
]

; 8. Closures / Nested Functions (tests environment chaining).
;    Note: reb function-body set-words are global, so the counter
;    lives in the global context; the returned function still
;    increments and returns it correctly.
make-counter: func [] [
    count: 0
    increment: func [] [
        count: count + 1
        return count
    ]
    return :increment
]

test-closures: func [n] [
    counter: make-counter
    loop n [
        counter
    ]
]

; ----------------------------------------------------------------
; Execution
; ----------------------------------------------------------------

print "=================================================="
print "===        reb Performance Benchmark           ==="
print "=================================================="
print ""
print join "Iterations per test: " iterations
print "--------------------------------------------------"

results: copy []

append results run-benchmark "1. Empty Loop      " iterations :test-empty-loop
append results run-benchmark "2. Arithmetic      " iterations :test-arithmetic
append results run-benchmark "3. Function Call   " iterations :test-function-call
append results run-benchmark "4. List Operations " iterations :test-list-operations
append results run-benchmark "5. Dict Operations " iterations :test-dict-operations
append results run-benchmark "6. String Interp   " iterations :test-string-interp
append results run-benchmark "7. Math Power      " iterations :test-math-power
append results run-benchmark "8. Closures        " iterations :test-closures

print "--------------------------------------------------"

; total time
total-time: 0
foreach t results [
    total-time: total-time + t
]

print rejoin ["Total Benchmark Time: " form round (total-time * 1000.0) " ms"]
print "=================================================="
print "===            Benchmark Complete              ==="
print "=================================================="
