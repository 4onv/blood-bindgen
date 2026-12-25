// skipped: internal: hidden symbol
__attribute__((weak)) int optional(int a);
__attribute__((visibility("hidden"))) int internal(int a);
__attribute__((visibility("default"))) int exported(int a);
__attribute__((visibility("protected"))) int shielded(int a);
int bindgen_abi_prefixed(int a);
