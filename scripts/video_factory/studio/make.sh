set -e
g++ -O3 -march=native -ffast-math -Wno-narrowing -DSECTION="$1" main.cpp -o "$2"
