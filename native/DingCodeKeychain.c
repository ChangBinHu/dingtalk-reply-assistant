// Small, version-independent Keychain client. No arbitrary services, paths or callers.
#define __STDC_WANT_LIB_EXT1__ 1
#include <Security/Security.h>
#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static const char service[] = "local.dingcode.floating.Playwright";
static const char account[] = "Playwright Extension";

static CFDataRef signer(SecCodeRef code) {
    SecStaticCodeRef disk = NULL;
    CFDictionaryRef info = NULL;
    CFDataRef result = NULL;
    if (SecCodeCopyStaticCode(code, kSecCSDefaultFlags, &disk)) return NULL;
    if (!SecCodeCopySigningInformation(disk, kSecCSSigningInformation, &info)) {
        CFArrayRef chain = CFDictionaryGetValue(info, kSecCodeInfoCertificates);
        if (chain && CFArrayGetCount(chain))
            result = SecCertificateCopyData((SecCertificateRef)CFArrayGetValueAtIndex(chain, 0));
        CFRelease(info);
    }
    CFRelease(disk);
    return result;
}

static bool authorized(void) {
    pid_t pid = getppid();
    SecCodeRef parent = NULL, self = NULL;
    SecRequirementRef requirement = NULL;
    CFNumberRef number = CFNumberCreate(NULL, kCFNumberIntType, &pid);
    const void *keys[] = { kSecGuestAttributePid }, *values[] = { number };
    CFDictionaryRef guest = CFDictionaryCreate(NULL, keys, values, 1,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    if (pid <= 1 || SecCodeCopyGuestWithAttributes(NULL, guest, 0, &parent) ||
        SecCodeCopySelf(0, &self) ||
        SecRequirementCreateWithString(CFSTR("identifier \"local.dingcode.floating.backend\""), 0, &requirement) ||
        SecCodeCheckValidity(parent, kSecCSStrictValidate, requirement)) return false;
    CFDataRef a = signer(self), b = signer(parent);
    return a && b && CFEqual(a, b) && getppid() == pid;
}

int main(int argc, char **argv) {
    if (argc != 2 || !authorized()) return 4;
    const char *op = argv[1];
    if (!strcmp(op, "probe")) return 0;
    bool readToken = !strcmp(op,"read");
    UInt32 size = 0;
    void *data = NULL;
    SecKeychainItemRef item = NULL;
    OSStatus status = SecKeychainFindGenericPassword(NULL, sizeof(service)-1, service,
        sizeof(account)-1, account, readToken ? &size : NULL, readToken ? &data : NULL, &item);
    if (status && status != errSecItemNotFound) return 5;
    if (!strcmp(op,"save")) {
        char token[44] = {0};
        if (fread(token,1,sizeof(token),stdin) != 43 ||
            strspn(token,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != 43) return 6;
        status = item ? SecKeychainItemModifyAttributesAndData(item,NULL,43,token)
                      : SecKeychainAddGenericPassword(NULL,sizeof(service)-1,service,
                           sizeof(account)-1,account,43,token,NULL);
        memset_s(token,sizeof(token),0,sizeof(token));
    } else if (!strcmp(op,"remove")) {
        status = item ? SecKeychainItemDelete(item) : errSecSuccess;
    } else if (!item) {
        return 3;
    } else if (readToken) {
        if (size != 43 || fwrite(data,1,size,stdout) != size) status = errSecParam;
        SecKeychainItemFreeContent(NULL,data);
    } else if (strcmp(op,"exists")) {
        return 6;
    }
    if (item) CFRelease(item);
    return status ? 5 : 0;
}
