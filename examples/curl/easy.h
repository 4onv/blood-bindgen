#include <curl/curl.h>

// curl_easy_setopt is variadic: one function for each type of argument.
static inline CURLcode easy_set_long(CURL *curl, CURLoption option, long value) {
    return curl_easy_setopt(curl, option, value);
}
static inline CURLcode easy_set_string(CURL *curl, CURLoption option, const char *value) {
    return curl_easy_setopt(curl, option, value);
}
// Sets the callback, transfers, and takes it back, so that curl does not keep the address of `context`.
static inline CURLcode easy_fetch(CURL *curl, curl_write_callback write, void *context) {
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, context);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, write);
    CURLcode code = curl_easy_perform(curl);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, NULL);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, NULL);
    return code;
}
