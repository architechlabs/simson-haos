"""Resolve callable people from the location's existing notification assignments."""


def assigned_phones(site, user_id):
    phones = (site.inventory or {}).get("phones", {})
    return [phone for endpoint, route in site.routes.items()
            if route["user_id"] == user_id and (phone := phones.get(endpoint))
            and phone.enabled and not phone.gateway]


def mapped_extension(site, endpoint, route):
    """Resolve the current number of the assigned endpoint."""
    if site.inventory is None:
        return route.get("extension")
    phone = site.inventory.get("phones", {}).get(endpoint)
    return phone.extension if phone and phone.enabled and not phone.gateway else None


def people_directory(site, users, caller_id, source):
    if caller_id not in users:
        return None
    caller = next((phone for phone in assigned_phones(site, caller_id) if phone.extension == source), None)
    if caller is None:
        return None
    result = []
    for user_id, user in users.items():
        if user_id == caller_id:
            continue
        for phone in assigned_phones(site, user_id):
            result.append({"name": (user.name or "Home Assistant user")[:80], "extension": phone.extension,
                           "video": caller.video and phone.video})
    return sorted(result, key=lambda item: (item["name"].casefold(), item["extension"]))
