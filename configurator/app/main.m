// SPDX-License-Identifier: GPL-2.0-only
// DaySetta Configurator: a native window around the Linux base's settings service (daysetta-hostd, http://192.168.77.1:8700).
// macOS runs on Linux's CPUs and memory and cannot see the machine's Wi-Fi, Bluetooth, GPU or sound hardware: the base owns
// them, and this app is how the user drives them from inside macOS (the pages are served by the base, so they match its version).
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>

static NSString *const kBase = @"http://192.168.77.1:8700/";

@interface AppDelegate : NSObject <NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate>
@property (strong) NSWindow *window;
@property (strong) WKWebView *web;
@end

@implementation AppDelegate
- (void)applicationDidFinishLaunching:(NSNotification *)n {
    NSRect r = NSMakeRect(0, 0, 940, 660);
    self.window = [[NSWindow alloc] initWithContentRect:r
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable | NSWindowStyleMaskFullSizeContentView
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"DaySetta Configurator";
    self.window.titlebarAppearsTransparent = YES;
    self.window.minSize = NSMakeSize(720, 480);
    WKWebViewConfiguration *cfg = [WKWebViewConfiguration new];
    self.web = [[WKWebView alloc] initWithFrame:r configuration:cfg];
    self.web.navigationDelegate = self; self.web.UIDelegate = self;
    self.web.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [self.web setValue:@NO forKey:@"drawsBackground"];
    self.window.contentView = self.web;
    [self.window center]; [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [self load];
}
- (void)load { [self.web loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:kBase] cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:8]]; }
- (void)reload:(id)s { [self load]; }
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)a { return YES; }
- (void)webView:(WKWebView *)w didFailProvisionalNavigation:(WKNavigation *)nav withError:(NSError *)e {
    NSString *html = @"<body style='font:15px -apple-system;text-align:center;padding-top:20vh;color:#666'><h2>Can't reach the DaySetta base</h2>"
        "<p>The Linux base's settings service is not answering on 192.168.77.1:8700.</p><p>Retrying…</p>"
        "<script>setTimeout(()=>location.href='http://192.168.77.1:8700/',3000)</script></body>";
    [w loadHTMLString:html baseURL:nil];
}
- (void)webView:(WKWebView *)w runJavaScriptAlertPanelWithMessage:(NSString *)m initiatedByFrame:(WKFrameInfo *)f completionHandler:(void (^)(void))ch {
    NSAlert *a = [NSAlert new]; a.messageText = m; [a beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse r) { ch(); }];
}
- (void)webView:(WKWebView *)w runJavaScriptConfirmPanelWithMessage:(NSString *)m initiatedByFrame:(WKFrameInfo *)f completionHandler:(void (^)(BOOL))ch {
    NSAlert *a = [NSAlert new]; a.messageText = m; [a addButtonWithTitle:@"OK"]; [a addButtonWithTitle:@"Cancel"];
    [a beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse r) { ch(r == NSAlertFirstButtonReturn); }];
}
- (void)webView:(WKWebView *)w runJavaScriptTextInputPanelWithPrompt:(NSString *)p defaultText:(NSString *)d initiatedByFrame:(WKFrameInfo *)f completionHandler:(void (^)(NSString *))ch {
    NSAlert *a = [NSAlert new]; a.messageText = p; [a addButtonWithTitle:@"OK"]; [a addButtonWithTitle:@"Cancel"];
    NSTextField *t = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 260, 24)]; t.stringValue = d ?: @""; a.accessoryView = t;
    [a beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse r) { ch(r == NSAlertFirstButtonReturn ? t.stringValue : nil); }];
}
@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        AppDelegate *d = [AppDelegate new]; app.delegate = d;
        NSMenu *bar = [NSMenu new]; app.mainMenu = bar;
        NSMenuItem *appItem = [bar addItemWithTitle:@"" action:nil keyEquivalent:@""]; NSMenu *am = [NSMenu new]; appItem.submenu = am;
        [am addItemWithTitle:@"About DaySetta Configurator" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
        [am addItem:[NSMenuItem separatorItem]];
        [am addItemWithTitle:@"Quit DaySetta Configurator" action:@selector(terminate:) keyEquivalent:@"q"];
        NSMenuItem *editItem = [bar addItemWithTitle:@"Edit" action:nil keyEquivalent:@""]; NSMenu *em = [[NSMenu alloc] initWithTitle:@"Edit"]; editItem.submenu = em;
        [em addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"]; [em addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
        [em addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"]; [em addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
        NSMenuItem *viewItem = [bar addItemWithTitle:@"View" action:nil keyEquivalent:@""]; NSMenu *vm = [[NSMenu alloc] initWithTitle:@"View"]; viewItem.submenu = vm;
        NSMenuItem *rl = [vm addItemWithTitle:@"Reload" action:@selector(reload:) keyEquivalent:@"r"]; rl.target = d;
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        [app run];
    }
    return 0;
}
