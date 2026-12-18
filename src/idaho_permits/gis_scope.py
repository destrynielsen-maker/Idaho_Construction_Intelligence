"""Work scope only for reviewed City GIS issues. No new permit or housing subtype."""
from collections import Counter
from datetime import datetime, date, timedelta
from hashlib import sha256
import json

from .collectors import idaho_falls, meridian_gis
from .progress import MOUNTAIN, PermitProgress


SOURCES = {
    meridian_gis.COLLECTOR: (meridian_gis.ISSUER, meridian_gis.SOURCE, meridian_gis.LAYER, 45),
    idaho_falls.ISSUER: (idaho_falls.ISSUER, idaho_falls.SOURCE, idaho_falls.LAYER_URL, 30),
}
FIELDS = ('key', 'state', 'issuer', 'permit_id', 'source_name', 'record_kind', 'stage',
          'issued_flag', 'issue_date', 'source_status', 'source_url', 'source_status_url',
          'address', 'project_name', 'progress_evidence_version', 'source_evidence', 'units')


def _digest(row, permits):
    """Bind exact site, date, source and type to the reviewed identity in both views."""
    if (row['record_kind'] != 'building_permit' or row['stage'] != 'issued'
            or row['issued_flag'] is not True or row.get('closed_date') is not None
            or row.get('source_disposition') is not None or row['evidence_conflicts'] != []
            or row.get('building_subtype') is not None or row.get('work_scope') is not None):
        return None
    if row.get('field_evidence', {}).get('address') != {
            'source_name': row['source_name'], 'source_url': row['source_url'], 'basis': 'source_reported'}:
        return None
    proof = [row.get(field) for field in FIELDS]
    if row['issuer'] == idaho_falls.ISSUER:
        p = permits.get(row['key'])
        if not p or p.source_name != idaho_falls.SOURCE or not isinstance(p.raw, dict):
            return None
        proof.extend((p.stage, p.project_name, p.building_use,
                      p.state, p.jurisdiction, p.permit_number, p.issued_date, p.permit_type,
                      p.status, p.address, p.source_url, p.raw))
    return sha256(json.dumps(proof, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _index(permits):
    result = {}
    objects = Counter()
    for permit in permits:
        if permit.state != 'ID' or permit.jurisdiction != idaho_falls.ISSUER:
            continue
        raw = permit.raw if isinstance(permit.raw, dict) else {}
        obj = raw.get('official_case_object_id')
        if type(obj) is int:
            objects[obj] += 1
        result[permit.key] = permit if permit.key not in result else None
    return {k: p for k, p in result.items() if p and isinstance(p.raw, dict)
            and type(p.raw.get('official_case_object_id')) is int
            and objects[p.raw['official_case_object_id']] == 1}


def _confirmed(progress, permits, collector, completed, generated):
    issuer, name, url, days = SOURCES[collector]
    prior = progress.saved_new_construction
    fresh = {}
    start = end = None
    if completed is not None:
        result, accepted, stamp = completed
        source = progress.sources['ID', issuer.upper(), name]
        start, end = (date.fromisoformat(v) for v in
                      (result.progress_coverage_start, result.progress_coverage_end))
        first, last = datetime.fromisoformat(generated), datetime.fromisoformat(stamp)
        if (result.source != collector or result.source_url != url or result.progress_source_name != name
                or result.status != 'ok' or result.progress_complete is not True
                or source['last_successful_refresh'] != stamp or source['source_url'] != url
                or source['coverage_start'] != start.isoformat() or source['coverage_end'] != end.isoformat()
                or not first.tzinfo or not last.tzinfo or first > last
                or not first.astimezone(MOUNTAIN).date() <= end <= last.astimezone(MOUNTAIN).date()
                or start != end - timedelta(days=days-1)):
            return set()
        # Rebuild from only the rows actually accepted by observe. A retained fact
        # must never fill a blank in the current evidence or undo a rejection.
        raw = {r['permit_id']: r for r in result.progress}
        if (len(raw) != len(result.progress) or any(r != raw.get(r['permit_id']) for r in accepted)
                or any(r['state'] != 'ID' or r['issuer'] != issuer for r in accepted)):
            return set()
        independent = PermitProgress()
        independent.observe(name, url, accepted, stamp, complete=True)
        if len(independent.permits) != len(accepted):
            return set()
        cases = _index(result.permits)
        fresh = {k: _digest(row, cases) for k, row in independent.permits.items() if k in REVIEWED}

    matches = set()
    for key, expected in REVIEWED.items():
        row = progress.permits.get(key)
        if (not row or row['issuer'] != issuer or row['source_name'] != name
                or row['key'] != key or _digest(row, permits) != expected):
            continue
        day = date.fromisoformat(row['issue_date'])
        if completed is not None and start <= day <= end:
            if fresh.get(key) == expected and row['last_observed_at'] == stamp:
                matches.add(key)
        elif key in prior:
            # Outage or outside the rolling window. Retain only the exact
            # previously published fact. Do not advance any observation clock.
            matches.add(key)
    return matches


def apply_reviewed_scopes(progress, permits, batches, generated):
    """Project once after all collectors and ordinary enrichment have finished."""
    cases = _index(permits)
    for collector in SOURCES:
        inputs = [info for info in batches if info[0].source == collector]
        if len(inputs) > 1:
            continue
        try:
            keys = _confirmed(progress, cases, collector, inputs[0] if inputs else None, generated)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            # An invalid optional proof cannot qualify its issuer or block the other.
            continue
        for key in keys:
            progress.permits[key]['work_scope'] = 'new_construction'


# Dec 17, 2026 City GIS review. Meridian verified New rows only, excluding
# report-owned IDs and conflicting dates. Idaho Falls primary issues only.
# Recompute with _digest on normalized rows before adding any derived scope.
REVIEWED = {
    'ID:IDAHO FALLS:COM26-00002': '294f281e5d8e32230dc6d77c9116c50cc47a7815dbb9156dddf94d34b33af028',
    'ID:IDAHO FALLS:COM26-00092': 'fac09b2543f84ddcf1cfb60c57b97eb214a33e6fcc09ccf3ef50eff3687a6209',
    'ID:IDAHO FALLS:COM26-00111': 'c2e0f2fcf8eacbbfd2f6ac06e8ccf882860705cbf249898dfbd0fc7c2b5e8acc',
    'ID:IDAHO FALLS:COM26-00115': 'eeff1c9f9fcb6b24c28fc1268640538390bf2787f5305b0bfc4571c1f7ea88b5',
    'ID:IDAHO FALLS:RES26-00317': '3f45456986493b36bea8ec243694a82bc7ad2545f358ee71b7cd58c30b29233a',
    'ID:IDAHO FALLS:RES26-00349': '4dafdb7f91a3cc4460580103a67cb6b29ffcbd68becd7c41ef492db151732e68',
    'ID:IDAHO FALLS:RES26-00356': '07f559c7f15d6ae22f736cdf2a2b47574a84f8c158826060af4171a6f05d78cd',
    'ID:IDAHO FALLS:RES26-00360': 'ec86e4c046149343298dd95d2ef0a809dd0a828491e923e0f8e478083dab8c65',
    'ID:IDAHO FALLS:RES26-00365': '101d7a755f75b81425fec5102bcef3c0e90fdfe6c67c16fa4612c3242739515e',
    'ID:IDAHO FALLS:RES26-00366': '370d16ed5226ddbf3d1304656aa7cab8fbd4eb169c02c2ab935cafeec153ed47',
    'ID:IDAHO FALLS:RES26-00375': '42998dc294340019cb114dc9fafca2395d6fc0862337a50cb66e3cff6594fe8d',
    'ID:IDAHO FALLS:RES26-00376': '5fcd9e34d7441904c50f501eb249cc850c7af0e286fd2fe7add2849423796d3e',
    'ID:IDAHO FALLS:RES26-00377': 'c30627e059944755f2b396a7fd1f2c9489b7c512c008f61c92ef957b330910be',
    'ID:IDAHO FALLS:RES26-00378': '3e003e252148b948dceea659e41fd11337c57e40d0f167e20c093d6308015036',
    'ID:IDAHO FALLS:RES26-00379': 'f221e9569a6c366fa4cd8fa9d4e2897249cfa4a32fdc6561a0fd5fdaa330cedc',
    'ID:IDAHO FALLS:RES26-00380': 'bb7e7190a5ef645bd8c7906988a36ec5d3930567867edd9f4698d5528bf665ac',
    'ID:IDAHO FALLS:RES26-00381': 'ad11223a68a9120f275bfca8c589d7fd9df1848ef97c8c516bd704264fca1c74',
    'ID:IDAHO FALLS:RES26-00382': '5ed2982683e10421aad3c5c3c866e6c1e5d8548632acae762ac4d8b0e0432cf7',
    'ID:IDAHO FALLS:RES26-00383': '927d049f5c826dbe0fc94fc18419bc0961380f28f5afc425a16ec341e1a3652e',
    'ID:IDAHO FALLS:RES26-00384': '09d630af842cd0aaa7ccb072eea67f42b832fe2cb6e10943412ad0e680d2f678',
    'ID:IDAHO FALLS:RES26-00385': '6b82dec4fbae9b63f19edc67328687206b4b65f311693a35975f8d81245aef46',
    'ID:IDAHO FALLS:RES26-00386': '636c3a477f7322f8efebe466768d7c454e4dcfdffa3faba83733a498fdf8fa4c',
    'ID:IDAHO FALLS:RES26-00387': 'c38972a26806a503998aae22c563fd52f84e06ee2850e54cd6decc2d6bc63a21',
    'ID:IDAHO FALLS:RES26-00388': 'ab15acb92094154bf792bf56fa0b4992145222650fbed09d870f394c1fd3d4f0',
    'ID:IDAHO FALLS:RES26-00389': 'd38b3a272058cb9fc6f43350003ea7b4342d6699ac0992b6b200ab7fdcc682b8',
    'ID:IDAHO FALLS:RES26-00390': 'a6108ca74fd269b809e651e2657e3f1e9cd431c329ed939c1977661de3864290',
    'ID:IDAHO FALLS:RES26-00391': 'b810346aba6ac64e75932a6e7e23503ff4c49c5e700c84ec966119043dcfcae7',
    'ID:IDAHO FALLS:RES26-00392': 'ea14464b763feeba16686563fc529e53395cf06b7f67e359051dfb30f5a0e590',
    'ID:IDAHO FALLS:RES26-00393': '779da6c365707d4f619b80892c626027c69a20952fafe6c6c476443e5f5ea3f8',
    'ID:IDAHO FALLS:RES26-00394': 'f89702f0c4a0b637aeaab466f001438931cf603e2f6e2fafa7466f6a0424619d',
    'ID:IDAHO FALLS:RES26-00395': '2881c1b775dc12bbf2baa015bc527657a67a60e7f4c0e56622358b7d290c628e',
    'ID:IDAHO FALLS:RES26-00452': '27fc9e5a33131c4e8a03649c42465a14efae7d2cd051819a21834dfb4876b70f',
    'ID:IDAHO FALLS:RES26-00453': 'a6cb10dadd7d912d09c1fb4476de1c38fb4107a1753def2eee7679d2e9a1638e',
    'ID:IDAHO FALLS:RES26-00454': 'c785b596241de66b1371f399d1d5c5e28f63ca1ca8ff717fd380951be9771347',
    'ID:IDAHO FALLS:RES26-00579': '2e8433792f0af551cdc9e3f2938f37b99a0a8709023bdd58e80d8a5de78655d3',
    'ID:IDAHO FALLS:RES26-00621': '51a76b20814fa3a16c622b5b3fbda61de254d8d97c2b3b3402a38f9998febf21',
    'ID:IDAHO FALLS:RES26-00655': '09008680f8d988294b78ae6fd5d7c972fe20b7aa74c037ff996da2eb68662549',
    'ID:IDAHO FALLS:RES26-00656': '5afb5333a33b34ddde5d64c947ad5ca3f36e7f90d41efcc32b0664ff779187e9',
    'ID:IDAHO FALLS:RES26-00657': '7c01fa4fbd505a8672e4d3c9665775488ae2ff12462fa12267fce86842d537ed',
    'ID:IDAHO FALLS:RES26-00658': 'a658bc28a0a96de45ed3ae2debb6e1f7208003b6eb36b7e3a53197b566329349',
    'ID:IDAHO FALLS:RES26-00659': 'bb734778a54443225065bd0095d04f251b8554eb2bc4316dbc34e80fb3b38ea8',
    'ID:IDAHO FALLS:RES26-00660': 'cb24e6075008a3cf075e3a84adf7cbc776f6e68b4df09f0bbe65f2fac4fc7c99',
    'ID:IDAHO FALLS:RES26-00673': '6e91ad6e6a8feb0f6a382ec5d2a4af0158700129a83872bd207f98e4c447967f',
    'ID:MERIDIAN:C-NEW-2026-0045': '003addead55890dad3018d56c014a04da83ea2b513468a0c9750f7f1dd322821',
    'ID:MERIDIAN:C-NEW-2026-0054': 'eb6240c2a77d918b0b08439f68c94a8df0fc3590c65e0eaae70edc2cce70ba05',
    'ID:MERIDIAN:R-NEW-2026-0943': '3e8ddd8465183451d0db963f3e6a64306e317ea3a1e8b16d26bf49eb492b62fa',
    'ID:MERIDIAN:R-NEW-2026-0991': '2b2fb8261f325e39f7a3ffeda04f043e0a9bbfdeed2239d3453ce9b25e4c80f6',
    'ID:MERIDIAN:R-NEW-2026-0992': '0fb800c89f851a4c8772d772bfc724b60e9ece32dfe00f097fe843ca8c1220db',
    'ID:MERIDIAN:R-NEW-2026-0996': 'fa127ac7691b4dcc93f0928ecf4e513982f0d923182fcccb9a466fd3babf615c',
    'ID:MERIDIAN:R-NEW-2026-0998': 'e2e62b5bd05e85956442cf3432365e953fab65bb5cf01e9bcf81a20cfea53e4a',
    'ID:MERIDIAN:R-NEW-2026-0999': '24ac9c68cf532a7ea628cca36ee7c901ca1e87ffbf34bf811fe5210c3fb54d63',
    'ID:MERIDIAN:R-NEW-2026-1002': '54217aa59890fb0463333e14bd5d5a7ed2f500efc28e09324589bf47da3f7fc9',
    'ID:MERIDIAN:R-NEW-2026-1004': '1aac9b59b742e7b3d9adb887eb31518a5eceecae941b19cfe1c30d36adab6622',
    'ID:MERIDIAN:R-NEW-2026-1006': '0e445fafb21141b9257da317a6876a88c92bc32e7e0e2e7570eddcc5bfb83735',
    'ID:MERIDIAN:R-NEW-2026-1013': 'd02104a98220265b1dc6d9e91b1d1cf6b0cc61c9addbe8678a7ce917ba636a24',
    'ID:MERIDIAN:R-NEW-2026-1016': 'c3c943a811ac3ade783515e01afed0f22fd334a4143a417d1a3331a0c1d17ffb',
    'ID:MERIDIAN:R-NEW-2026-1017': '96d11b7365b43943976a006f5453225309e828d9afa3152299ff06122174cabd',
    'ID:MERIDIAN:R-NEW-2026-1018': '4fe304c4cc286b2c300dd7c9d0c299ee5aa65e45f7bc3f9eaac911f8e600d7d8',
    'ID:MERIDIAN:R-NEW-2026-1019': 'b581fa06aeda7e2a84af89b896fb3113f8ad44cff8a397152734c8e641f6f8c7',
    'ID:MERIDIAN:R-NEW-2026-1021': '96ba9c4e05870d4a2e18b0b6c284459f12d63a981708ce62dbe58828a8662dc3',
    'ID:MERIDIAN:R-NEW-2026-1022': '70c314440d2d98d871f2f046e20740bbaf98101e0c7d155d291e343044fbbe65',
    'ID:MERIDIAN:R-NEW-2026-1023': 'cfd9f6446518767ed8a7c1a13515c613f560d53e3d29a032d0eaa9f496e73d07',
    'ID:MERIDIAN:R-NEW-2026-1024': '7d4e7d41b1a2b3a362947e1314fdd9809cf44756250e2a76042d5853933a28b8',
    'ID:MERIDIAN:R-NEW-2026-1025': 'c2c111b9ebe1c12b5286336982c75ff327c936e94490e8ed753bd2da69242822',
    'ID:MERIDIAN:R-NEW-2026-1026': 'f4f783e2bbcd7857dd42c1f828cf65c86033cc21d057cff173db333e19c9086d',
    'ID:MERIDIAN:R-NEW-2026-1027': '6d9e0f5895428f88f601c2371004fb019cd02e4cd7ec8fe40e0973bd613b631b',
    'ID:MERIDIAN:R-NEW-2026-1028': '95c7b98f6ce1b96ac0d9a66528dae77d48acb9d7d302b886d95cdee65a9657b4',
    'ID:MERIDIAN:R-NEW-2026-1029': 'bfeb76c0cd709034025175880a7bd1bb758408f7825d079dd573803fb37c8073',
    'ID:MERIDIAN:R-NEW-2026-1030': 'e407a14cdd16c5e62c167033c57052ad5ad3d72215be388653386eb4afd46e74',
    'ID:MERIDIAN:R-NEW-2026-1031': 'a311278d9031cdf4b0b47b877645f25b1f83a6d600590a7be8929a2ca209547e',
    'ID:MERIDIAN:R-NEW-2026-1032': '67231326298c925ab2a70b200d34e32b9bc2d3652d9d126a4e9abaec6e7b9873',
    'ID:MERIDIAN:R-NEW-2026-1033': '31cfb6c601f900cf40deaf04b924e18aa492a2101570f0042f20388b0958f55c',
    'ID:MERIDIAN:R-NEW-2026-1035': '8e776b6c61db86ed5e9574cddbfb770b3a2ce21e936e699e37f0d854060a62f9',
    'ID:MERIDIAN:R-NEW-2026-1036': '5d7a4960e0bd55cf6ae48c7061c744087b8499e8c6f866d89d6a9aacf3f82e4c',
    'ID:MERIDIAN:R-NEW-2026-1037': 'e2314f725fdde9f8c2305936de1b364d74e42827d1cafe9f06b5410e66d91c95',
    'ID:MERIDIAN:R-NEW-2026-1042': 'fcd1c4dcf6a76d3b21fa1cfdbb882764dc7d023d7643245b2a3b293f49edcbc3',
    'ID:MERIDIAN:R-NEW-2026-1043': 'b8ea4ee78fee7098fb4b3cf235730564f7c6ba6754ba4f0117fc6a5fa9b83579',
    'ID:MERIDIAN:R-NEW-2026-1044': '4cf6eeabf50974210b7cc1b6c3641b6bffc9cb8beea3ae86e1c028e90cc21cef',
    'ID:MERIDIAN:R-NEW-2026-1045': '8d75026a4a4fb5d138c846b187ee67833f5df25fc83ee5bdbd878fdb876093b5',
    'ID:MERIDIAN:R-NEW-2026-1046': '42614e933304acf86a7ee0a96a974415d9b5b1343bb0f772d7e3cbe352e4b1d1',
    'ID:MERIDIAN:R-NEW-2026-1047': '142360d2a5045adc9e0783ef9aa3a0ffb033860c54cccca419dbd6354dbe293c',
    'ID:MERIDIAN:R-NEW-2026-1050': '781a59d8ef17aea88f4cd508c5aa512b948bcc339096c2b19e095d80d714a0da',
    'ID:MERIDIAN:R-NEW-2026-1051': 'c91d5180a6136ff5c37a79271eaaa63ead4c550ec71d52c670c2495069ff56c6',
    'ID:MERIDIAN:R-NEW-2026-1052': 'ce68ee0f077c435c637e3dd4509fc32ac9c0c02fdf20d92b0426f2f86518e7a9',
    'ID:MERIDIAN:R-NEW-2026-1053': '0a7974f04289b042e5552117bb1e6179cf5e5ea55d58ed6c297f0bc7d0d1702f',
    'ID:MERIDIAN:R-NEW-2026-1054': '546d69cfef3168dd544b48b1c422fb0779fe228a27437c7396a785751a8965ea',
    'ID:MERIDIAN:R-NEW-2026-1055': '99a58cc9fcf6faee078395f58f74da1233c0b1f50bc940f5d34f47f062ca10e6',
    'ID:MERIDIAN:R-NEW-2026-1056': 'b0691204f0af118bcd5fcce7e6fedf33df6cbdff418d8b84ad92d62ddcc28c96',
    'ID:MERIDIAN:R-NEW-2026-1057': '3ca508acda9e6bd0b180455f87eb1055282b5e17239ea0b476098feb6c2afce8',
    'ID:MERIDIAN:R-NEW-2026-1058': '91d123a77971d2d10b6d2c58a71e0663dad3617a9cd5404b91b0a9a90fc32bee',
    'ID:MERIDIAN:R-NEW-2026-1059': '7bbc94789c9c4a59a73c80940ebf29123f40a4c881efa417d81063447b4f98ec',
    'ID:MERIDIAN:R-NEW-2026-1060': 'a425644aedf9cf749474f1fd68e98d7223f4e649179ef6764b1814c821397632',
    'ID:MERIDIAN:R-NEW-2026-1061': 'b25e521b1968d774fe80938fa29ed79a56fdc7d1de21c897197042aef564eae3',
    'ID:MERIDIAN:R-NEW-2026-1062': '6c9b1ab5aeb1ad6a56c78bddd4777581272ef0a35c9643d6bd50f34b16b8e4fa',
    'ID:MERIDIAN:R-NEW-2026-1063': 'f53110906a1bcc6bf52890300f7f4db64f4cc8c564de784165578052681b17cd',
    'ID:MERIDIAN:R-NEW-2026-1064': 'e38d67b46bb9e86820cf4a2da822a7f7059849a6ccbe384148325591ab2d4142',
    'ID:MERIDIAN:R-NEW-2026-1065': '2415be23ea348fbf248850eeb4f9772766b472b3291b2418a125eeff896d043f',
    'ID:MERIDIAN:R-NEW-2026-1066': '3fd665dfcfb6393a22728816ec3666332462f0db8487401f1186652a1bc368e7',
    'ID:MERIDIAN:R-NEW-2026-1067': '70f4ff3a083490bc5bcca3a41e0aff572ad4556e6509304d59ae31a08c85a2b0',
    'ID:MERIDIAN:R-NEW-2026-1068': 'cc15d9327384d4e2eec9f34c7c2065d260cef1e45b07b518c90a1d6868dee2c6',
    'ID:MERIDIAN:R-NEW-2026-1069': '1fa5f7ff63354d2c8addc897e8620c98b7a6d0fa82bb950cd2b3440b02f95cd8',
    'ID:MERIDIAN:R-NEW-2026-1070': '5f80193bcbe78118b33a227bf321de55446ac65ed8fb226764bfe378aa8706e1',
    'ID:MERIDIAN:R-NEW-2026-1071': '34cecc57d73152039ac2176a251fca6337896b0c3638b0779cfd733a3a798071',
    'ID:MERIDIAN:R-NEW-2026-1072': '679b380d9e37c512d69b798cebed6a4ce562b5a88633c2c16ee33e756e9d08c6',
    'ID:MERIDIAN:R-NEW-2026-1073': '53c22b8b7f1bc8354c3ad8c7ce1146d736f0f2f70811c20009009e7a86dfddd3',
    'ID:MERIDIAN:R-NEW-2026-1074': '4cff21234da4e4059d1fad554217bfaa4ae5437083342c4a569436630499fd1e',
    'ID:MERIDIAN:R-NEW-2026-1075': '0d03116ab104de7c520b90b1ddc4b1c271b1e981e0e508b60c67c80f54aa380e',
    'ID:MERIDIAN:R-NEW-2026-1076': 'e9260759b001d5a3ef0b932fe60dfafcd03ad44e8332262dffbaf4b26ab3137e',
    'ID:MERIDIAN:R-NEW-2026-1077': '41ff6202d1559c5e422ff5596449c3e639aa4205ccacda381f51a68246fe2e69',
    'ID:MERIDIAN:R-NEW-2026-1078': '81aa2e33d0c5b5a7a37c4b362d528cee41fe331ee5885ef111bc1b388781d758',
    'ID:MERIDIAN:R-NEW-2026-1079': '5665b2ff0fb8e9018fd6c46d884c557720efcf6a81001e7e2eee18c18e2aa058',
    'ID:MERIDIAN:R-NEW-2026-1091': '30db58434c9d59d93523ace351b5bee93fdcc9c0246ace77625e830b62c13c67',
    'ID:MERIDIAN:R-NEW-2026-1092': 'c75f2962221137c1500f075112ca57d21d8345f24c73381bc8784a2b5f976899',
}
