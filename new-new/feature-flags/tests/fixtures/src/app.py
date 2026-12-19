from flags import Flags

ff = Flags.load("flags.json", env="prod")


def render(user):
    if ff.enabled("new-checkout", subject=user):
        return "new"
    if flag("old-banner"):
        return "banner"
    if flag('soon') or flag("killed"):
        return "soon"
    return "old"
