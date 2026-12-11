#include <stdio.h>
#include <stdlib.h>
int main(void) {
    long long n = 10000000, count = 0;
    long long *comp = calloc(n, 8);
    for (int rep = 0; rep < 5; rep++) {
        count = 0;
        for (long long i = 0; i < n; i++) comp[i] = 0;
        for (long long i = 2; i < n; i++)
            if (!comp[i]) { count++; for (long long j = i*i; j < n; j += i) comp[j] = 1; }
    }
    printf("%lld\n", count);
}
