Rebol [
    Title: "reb benchmark"
]

; Measures the reb interpreter on a set of small kernels: loops,
; arithmetic, function calls, recursion, strings, blocks, dicts,
; serialization and python interop.
;
; Run:  python reb.py examples/benchmark.reb

time-mod: import "time"
math-mod: import "math"
sys-mod: import "sys"

; ----------------------------------------------------------------
; helpers
; ----------------------------------------------------------------

pad: func [s w] [
    s: to-string s
    while [(length? s) < w] [
        s: join s " "
    ]
    return s
]

bench: func [label n body] [
    start: time-mod/perf_counter
    loop n [do body]
    total: time-mod/perf_counter - start
    print rejoin [
        pad label 28
        pad form round (total * 1000000.0 / n) 8
        " us/op   "
        pad form round (total * 1000.0) 7
        " ms total"
    ]
    return total
]

; ----------------------------------------------------------------
; benchmark bodies (evaluated with do, so set-words are global)
; ----------------------------------------------------------------

; integer loop: 500 additions with a while condition each step
sum-body: [
    sum: 0
    i: 1
    while [i <= 500] [
        sum: sum + i
        i: i + 1
    ]
]

; user function call with one argument
add-one: func [x] [
    return x + 1
]
call-body: [
    r: add-one 42
]

; naive recursion: fib 15 is ~1973 calls
fib: func [n] [
    either n < 2 [
        n
    ] [
        (fib (n - 1)) + (fib (n - 2))
    ]
]
fib-body: [
    r: fib 15
]

; string building: repeated joins
str-body: [
    s: ""
    i: 0
    while [i < 100] [
        s: join s "ab"
        i: i + 1
    ]
]

; block building: append with growth
blk-body: [
    b: copy []
    i: 0
    while [i < 200] [
        append b i
        i: i + 1
    ]
]

; series find over 1000 items
find-body: [
    r: find lookup-blk 999
]

; sort of a reversed 1000-item block
sort-body: [
    r: sort copy rev-blk
]

; dict: build 100 pairs, then a lookup
dict-body: [
    pairs: copy []
    i: 0
    while [i < 100] [
        append pairs join "k" i
        append pairs i
        i: i + 1
    ]
    d: dict pairs
    r: select d "k50"
]

; block dialect: reduce evaluates each slot
reduce-body: [
    r: reduce [1 + 1 2 * 2 3 + 4 "str" [nested block]]
]

; conversions and serialization
tostr-body: [
    s: to-string 1234567
]
mold-body: [
    r: mold [a b c 1 2 3 [x y z]]
]

; python interop: one call through a path
py-body: [
    r: math-mod/sqrt 144
]

; ----------------------------------------------------------------
; setup data
; ----------------------------------------------------------------

lookup-blk: copy []
i: 1
while [i <= 1000] [
    append lookup-blk i
    i: i + 1
]
rev-blk: reverse copy lookup-blk

; ----------------------------------------------------------------
; run
; ----------------------------------------------------------------

print "reb benchmark"
print join "python " sys-mod/version
print "-----------------------------------------------"

bench "integer loop x500"        400   sum-body
bench "func call"                50000 call-body
bench "recursion (fib 15)"       20    fib-body
bench "string join x100"         300   str-body
bench "block append x200"        300   blk-body
bench "find in block (1000)"     2000  find-body
bench "sort 1000 items"          30    sort-body
bench "dict 100 pairs + select"      200   dict-body
bench "reduce 6 slots"           10000 reduce-body
bench "to-string integer"        50000 tostr-body
bench "mold block"               20000 mold-body
bench "math/sqrt (interop)"      20000 py-body

print "-----------------------------------------------"
print "done."
