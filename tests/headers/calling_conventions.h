// Blood calls, and is called, only as C does by default. A callback of another convention looks the same in the IR.
// skipped: windows: calling convention
// skipped: preserved: calling convention
// skipped: windows_callback: calling convention
// skipped: returns_windows: calling convention
// skipped: windows_hook: calling convention
// flags: --wrap
typedef int (__attribute__((ms_abi)) *windows_op)(int, int);

__attribute__((ms_abi)) int windows(int a, int b);
__attribute__((preserve_most)) int preserved(int a);
void windows_callback(windows_op op);
windows_op returns_windows(void);
extern windows_op windows_hook;
__attribute__((sysv_abi)) int system_v(void (*done)(int));
