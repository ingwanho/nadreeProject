"""Publication exceptions for the customer availability search only."""
from sqlalchemy import and_, exists, func, or_, select


# The designated test organization stays usable through its existing business
# APIs, but its root and descendants are not listed in public rental searches.
# Match its stable master ID rather than an account email or a display name.
PUBLIC_SEARCH_EXCLUDED_ROOT_IDS = ("168c53cb-7d42-47ea-b5c4-33e5dd01753b",)


def public_search_predicate(master):
    root = master.alias("public_search_excluded_root")
    subtree = or_(master.c.spot_master_id == root.c.spot_master_id,
                  func.substr(master.c.unit_code, 1, func.length(root.c.unit_code) + 1) == root.c.unit_code + "-")
    excluded = select(1).select_from(root).where(and_(
        root.c.spot_master_id.in_(PUBLIC_SEARCH_EXCLUDED_ROOT_IDS),
        root.c.contract_id == master.c.contract_id,
        root.c.org_id == master.c.org_id,
        subtree))
    return ~exists(excluded)
