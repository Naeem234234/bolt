#include <stdio.h>
static long long iterate(double cx, double cy) {
    double x = 0, y = 0; long long i = 0;
    while (i < 1000 && x*x + y*y <= 4.0) { double t = x*x - y*y + cx; y = 2.0*x*y + cy; x = t; i++; }
    return i;
}
int main(void) {
    long long total = 0;
    for (long long py = 0; py < 600; py++)
        for (long long px = 0; px < 800; px++)
            total += iterate(px / 320.0 - 2.0, py / 300.0 - 1.0);
    printf("%lld\n", total);
}
