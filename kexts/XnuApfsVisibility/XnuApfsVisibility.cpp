// The board keeps System/Data and xART in one ISC container. APFS marks ISC
// containers OSInternal on probe/reconcile, hiding our main disk from
// DiskManagement. Preserve the visibility correction previously hosted by
// NativeRamBlock, independently of the disk transport.
#include <IOKit/IOService.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOTimerEventSource.h>

class XnuApfsVisibility : public IOService {
    OSDeclareDefaultStructors(XnuApfsVisibility)
    IOWorkLoop *loop = nullptr;
    IOTimerEventSource *timer = nullptr;

    static void refresh(OSObject *owner, IOTimerEventSource *source)
    {
        auto *self = static_cast<XnuApfsVisibility *>(owner);
        self->getProvider()->removeProperty("OSInternal");
        source->setTimeoutMS(2000);
    }
public:
    bool start(IOService *provider) override
    {
        if (!IOService::start(provider)) return false;
        loop = IOWorkLoop::workLoop();
        timer = IOTimerEventSource::timerEventSource(this, refresh);
        if (!loop || !timer || loop->addEventSource(timer) != kIOReturnSuccess) return false;
        provider->removeProperty("OSInternal");
        timer->setTimeoutMS(100);
        registerService();
        return true;
    }
    void stop(IOService *provider) override
    {
        if (timer) {
            timer->cancelTimeout();
            if (loop) loop->removeEventSource(timer);
        }
        IOService::stop(provider);
    }
    void free() override
    {
        OSSafeReleaseNULL(timer);
        OSSafeReleaseNULL(loop);
        IOService::free();
    }
};
OSDefineMetaClassAndStructors(XnuApfsVisibility, IOService)

#include <mach/kmod.h>
extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
