#include <stdio.h>
#include <stdlib.h>
int main(void) {
    long long n = 600;
    double *a = calloc(n*n, 8), *b = calloc(n*n, 8), *c = calloc(n*n, 8);
    for (long long i = 0; i < n*n; i++) { a[i] = i % 7; b[i] = i % 11; }
    for (long long i = 0; i < n; i++)
        for (long long k = 0; k < n; k++) {
            double x = a[i*n+k];
            for (long long j = 0; j < n; j++) c[i*n+j] += x * b[k*n+j];
        }
    double t = 0; for (long long i = 0; i < n; i++) t += c[i*n+i];
    printf("%.10g\n", t);
}
