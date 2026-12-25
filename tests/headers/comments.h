/** A point, with // /* mess: ${x} "quoted" \ é */
typedef struct point {
    int x;   /* trailing */
    int y;   ///< Doxygen trailing
    /* above a field */
    int z;
} point;

typedef struct handle handle; // opaque

/* ------------------------------ */
/* Section title                  */
/* ------------------------------ */
int framed(void);

// Window functions
int open_window(void);   // Open it
void close_window(void); // Close it

/// @brief Adds two numbers.
/// @param[in] a first
/// @returns the sum
int add(int a, int b);

int below(void);
/*
   below() is documented under it.
*/

enum mode {
    OFF, // no power
    ON   /* powered */
};

/* Error codes */
#define OK 0
#define BAD 1 /* broken */
