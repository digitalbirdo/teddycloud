/* Stand-in for the Avahi client when no Avahi daemon is reachable: Shairport Sync gets a client
   handle that never reaches the running state, so it never registers anything itself. The audio
   bridge announces the AirPlay service with its own mDNS responder instead. */
#include <stddef.h>

static char dummy_client;

void *avahi_client_new(const void *poll_api, int flags, void *callback, void *userdata, int *error)
{
    (void)poll_api; (void)flags; (void)callback; (void)userdata;
    if (error)
        *error = 0;
    return &dummy_client;
}

void avahi_client_free(void *client) { (void)client; }

int avahi_client_errno(void *client) { (void)client; return 0; }

/* the remote-control (DACP) browser would need a real client */
void *avahi_service_browser_new(void *client, int interface, int protocol, const char *type,
                                const char *domain, int flags, void *callback, void *userdata)
{
    (void)client; (void)interface; (void)protocol; (void)type; (void)domain; (void)flags;
    (void)callback; (void)userdata;
    return NULL;
}

int avahi_service_browser_free(void *browser) { (void)browser; return 0; }
