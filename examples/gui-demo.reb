Rebol [
    Title: "reb VID demo"
]

result: none

view [
    window "reb VID demo" 420x220
    text "Temperature converter"
    below
    celsius: field "20"
    across
    button "To Fahrenheit" [
        c: to-integer entry_get celsius
        entry_set fahrenheit c * 9 / 5 + 32
    ]
    button "Quit" [ quit ]
    below
    fahrenheit: field "68" size 120x30
]
