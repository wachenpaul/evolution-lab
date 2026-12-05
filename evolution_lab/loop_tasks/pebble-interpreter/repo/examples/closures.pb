fn make_counter() {
    let count = 0;
    return fn() {
        count = count + 1;
        return count;
    };
}
let next = make_counter();
next();
print(next(), next());
let words = {"one": 1, "two": 2};
for key in words { print(key, words[key]); }
