def evens(xs):
    for x in xs:
        if x % 2: xs.remove(x)
    return xs
