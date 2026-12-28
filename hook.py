from plugins.compass.app.compass_svc import CompassService

name = 'Compass'
description = 'Use the compass to Navigate Caldera'
address = None
# What Caldera can do with this plugin while the server runs
live = ('on', 'off', 'reload')


async def enable(services):
    """Add the two routes of the Compass page to the server. services holds the services of Caldera by name."""
    app = services.get('app_svc').application
    compass_svc = CompassService(services)
    app.router.add_route('POST', '/api/v2/plugins/compass/layer', compass_svc.generate_layer)
    app.router.add_route('POST', '/api/v2/plugins/compass/adversary', compass_svc.create_adversary_from_layer)
