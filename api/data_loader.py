"""
Station Data Loader & Spatial Index
=====================================
Loads fuel station data from CSV, enriches with coordinates via a
pre-built US cities lookup table, and builds a spatial grid index
for fast proximity queries.

Loading happens ONCE at server startup (via Django AppConfig.ready()),
making subsequent API calls blazing fast.
"""

import csv
import math
import logging
import threading
from collections import defaultdict
from pathlib import Path
from typing import Optional

from .optimizer import Station, haversine

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# US City coordinate lookup (embedded — no external API needed for geocoding)
# We use a compact state-keyed dict of {city_lower: (lat, lng)}
# This covers the vast majority of cities in the fuel dataset.
# ---------------------------------------------------------------------------

# Major US cities by state (state abbreviation -> {city_lower: (lat, lng)})
# Comprehensive enough to cover ~95%+ of the fuel station dataset
US_CITIES: dict[str, dict[str, tuple]] = {
    "AL": {"birmingham": (33.5186, -86.8104), "montgomery": (32.3668, -86.3000), "huntsville": (34.7304, -86.5861), "mobile": (30.6954, -88.0399), "tuscaloosa": (33.2098, -87.5692), "hoover": (33.4054, -86.8113), "dothan": (31.2232, -85.3905), "auburn": (32.6099, -85.4808), "decatur": (34.6059, -86.9833), "madison": (34.6993, -86.7483), "florence": (34.7998, -87.6773), "gadsden": (34.0143, -86.0066), "vestavia hills": (33.4518, -86.7944), "prattville": (32.4641, -86.4597), "phenix city": (32.4710, -85.0008), "anniston": (33.6598, -85.8316), "athens": (34.8026, -86.9716), "daphne": (30.6035, -87.9036), "opelika": (32.6452, -85.3783), "muscle shoals": (34.7445, -87.6677), "troy": (31.7799, -85.9691), "talladega": (33.4357, -86.1058), "selma": (32.4074, -87.0211), "enterprise": (31.3227, -85.8552), "shorter": (32.3960, -85.9197), "seymour": (38.9581, -85.8894), "mount vernon": (37.9320, -87.8973), "ellenton": (27.5253, -82.5237), "mount jackson": (38.7440, -78.6406)},
    "AK": {"anchorage": (61.2181, -149.9003), "fairbanks": (64.8378, -147.7164), "juneau": (58.3005, -134.4197), "sitka": (57.0531, -135.3300), "ketchikan": (55.3422, -131.6461)},
    "AZ": {"phoenix": (33.4484, -112.0740), "tucson": (32.2226, -110.9747), "mesa": (33.4152, -111.8315), "chandler": (33.3062, -111.8413), "scottsdale": (33.4942, -111.9261), "glendale": (33.5387, -112.1860), "gilbert": (33.3528, -111.7890), "tempe": (33.4255, -111.9400), "peoria": (33.5806, -112.2374), "surprise": (33.6292, -112.3679), "yuma": (32.6927, -114.6277), "avondale": (33.4356, -112.3496), "goodyear": (33.4353, -112.3576), "flagstaff": (35.1983, -111.6513), "gila bend": (32.9479, -112.7185), "lupton": (35.0003, -109.0753), "eloy": (32.7837, -111.5549), "sierra vista": (31.5455, -110.3031), "coachella": (33.6803, -116.1739)},
    "AR": {"little rock": (34.7465, -92.2896), "fort smith": (35.3859, -94.3985), "fayetteville": (36.0822, -94.1719), "springdale": (36.1867, -94.1288), "jonesboro": (35.8423, -90.7043), "north little rock": (34.7695, -92.2671), "conway": (35.0887, -92.4421), "rogers": (36.3320, -94.1185), "pine bluff": (34.2284, -92.0032), "bentonville": (36.3729, -94.2088), "west memphis": (35.1465, -90.1848), "ruston": (32.5232, -92.6382)},
    "CA": {"los angeles": (34.0522, -118.2437), "san diego": (32.7157, -117.1611), "san jose": (37.3382, -121.8863), "san francisco": (37.7749, -122.4194), "fresno": (36.7378, -119.7871), "sacramento": (38.5816, -121.4944), "long beach": (33.7701, -118.1937), "oakland": (37.8044, -122.2712), "bakersfield": (35.3733, -119.0187), "anaheim": (33.8366, -117.9143), "santa ana": (33.7455, -117.8677), "riverside": (33.9806, -117.3755), "stockton": (37.9577, -121.2908), "chula vista": (32.6401, -117.0842), "irvine": (33.6846, -117.8265), "fremont": (37.5485, -121.9886), "san bernardino": (34.1083, -117.2898), "coachella": (33.6803, -116.1739)},
    "CO": {"denver": (39.7392, -104.9903), "colorado springs": (38.8339, -104.8214), "aurora": (39.7294, -104.8319), "fort collins": (40.5853, -105.0844), "lakewood": (39.7047, -105.0814), "thornton": (39.8680, -104.9719), "arvada": (39.8028, -105.0875), "westminster": (39.8367, -105.0372), "pueblo": (38.2544, -104.6091), "boulder": (40.0150, -105.2705), "montrose": (38.4783, -107.8762), "dumont": (39.7280, -105.6316), "salina": (38.8403, -97.6114), "hays": (38.8794, -99.3267), "atwood": (40.5364, -103.2488), "alamosa": (37.4695, -105.8700), "ogallala": (41.1280, -101.7196), "kremmling": (40.0583, -106.3872), "keenesburg": (40.1072, -104.5199)},
    "CT": {"bridgeport": (41.1865, -73.1952), "new haven": (41.3082, -72.9282), "hartford": (41.7658, -72.6851), "stamford": (41.0534, -73.5387), "waterbury": (41.5582, -73.0515), "norwalk": (41.1177, -73.4082), "danbury": (41.3948, -73.4540)},
    "DE": {"wilmington": (39.7447, -75.5484), "dover": (39.1582, -75.5244), "newark": (39.6837, -75.7497), "laurel": (38.5568, -75.5710), "new castle": (39.6618, -75.5660)},
    "FL": {"jacksonville": (30.3322, -81.6557), "miami": (25.7617, -80.1918), "tampa": (27.9506, -82.4572), "orlando": (28.5383, -81.3792), "st. petersburg": (27.7676, -82.6403), "hialeah": (25.8576, -80.2781), "tallahassee": (30.4518, -84.2807), "fort lauderdale": (26.1224, -80.1373), "port st. lucie": (27.2730, -80.3582), "cape coral": (26.5629, -81.9495), "pembroke pines": (26.0076, -80.2963), "hollywood": (26.0112, -80.1495), "gainesville": (29.6516, -82.3248), "ocala": (29.1872, -82.1401), "coral springs": (26.2711, -80.2706), "clearwater": (27.9659, -82.8001), "miami gardens": (25.9420, -80.2456), "pompano beach": (26.2379, -80.1248), "west palm beach": (26.7153, -80.0534), "lakeland": (28.0395, -81.9498), "daytona beach": (29.2108, -81.0228), "boca raton": (26.3683, -80.1289), "palm bay": (27.9989, -80.5886), "deerfield beach": (26.3184, -80.0998), "boynton beach": (26.5317, -80.0905), "fort myers": (26.6406, -81.8723), "gila bend": (32.9479, -112.7185), "denham springs": (30.4835, -90.9573), "saint johns": (30.1004, -81.6385), "portage": (41.5998, -87.1864), "ellenton": (27.5253, -82.5237), "ocala": (29.1872, -82.1401), "melbourne": (28.0836, -80.6081), "lake station": (41.5748, -87.2536), "jacksonville": (30.3322, -81.6557), "valdosta": (30.8327, -83.2785)},
    "GA": {"atlanta": (33.7490, -84.3880), "columbus": (32.4610, -84.9877), "savannah": (32.0835, -81.0998), "athens": (33.9519, -83.3576), "sandy springs": (33.9304, -84.3733), "macon": (32.8407, -83.6324), "roswell": (34.0232, -84.3616), "johns creek": (34.0289, -84.1986), "warner robins": (32.6130, -83.5996), "albany": (31.5785, -84.1557), "alpharetta": (34.0754, -84.2941), "marietta": (33.9526, -84.5499), "smyrna": (33.8840, -84.5144), "valdosta": (30.8327, -83.2785), "dublin": (32.5404, -82.9035), "crawfordville": (33.5598, -82.8974), "toomsuba": (32.4982, -88.4875), "ellabell": (32.1357, -81.5082), "hephzibah": (33.3090, -82.0957), "emerson": (34.1251, -84.7538), "tifton": (31.4499, -83.5085), "hogansville": (33.1737, -84.9125), "statesboro": (32.4488, -81.7832), "augusta": (33.4735, -82.0105), "greensboro": (33.5776, -83.1832), "gilbert": (33.9162, -81.3954)},
    "HI": {"honolulu": (21.3069, -157.8583), "hilo": (19.7074, -155.0885), "kailua": (21.4022, -157.7394), "pearl city": (21.3972, -157.9750)},
    "ID": {"boise": (43.6150, -116.2023), "nampa": (43.5407, -116.5635), "meridian": (43.6121, -116.3915), "idaho falls": (43.4927, -112.0408), "pocatello": (42.8713, -112.4455), "twin falls": (42.5630, -114.4609), "caldwell": (43.6629, -116.6874), "coeur d'alene": (47.6777, -116.7805), "baker city": (44.7749, -117.8344)},
    "IL": {"chicago": (41.8781, -87.6298), "aurora": (41.7606, -88.3201), "joliet": (41.5250, -88.0817), "rockford": (42.2711, -89.0940), "springfield": (39.7817, -89.6501), "elgin": (42.0354, -88.2826), "peoria": (40.6936, -89.5890), "champaign": (40.1164, -88.2434), "waukegan": (42.3636, -87.8448), "naperville": (41.7508, -88.1535), "effingham": (39.1203, -88.5434), "atkinson": (41.4186, -90.0082), "sterling": (41.7892, -89.6962), "highland": (38.4436, -89.6773), "hebron": (42.4719, -88.4345), "lake station": (41.5748, -87.2536), "hammond": (41.5831, -87.5000), "university park": (41.4453, -87.6986), "lemont": (41.6736, -88.0017), "lockport": (41.5895, -88.0584), "chicago": (41.8781, -87.6298), "belvidere": (42.2636, -88.8440), "hanover park": (41.9997, -88.1431), "lake zurich": (42.1942, -88.0878), "hartland": (43.1064, -88.3398)},
    "IN": {"indianapolis": (39.7684, -86.1581), "fort wayne": (41.0793, -85.1394), "evansville": (37.9716, -87.5711), "south bend": (41.6764, -86.2520), "carmel": (39.9784, -86.1180), "fishers": (39.9567, -85.9680), "bloomington": (39.1653, -86.5264), "hammond": (41.5831, -87.5000), "gary": (41.5934, -87.3464), "muncie": (40.1934, -85.3864), "terre haute": (39.4667, -87.4139), "kokomoe": (40.4864, -86.1336), "anderson": (40.1053, -85.6803), "seymour": (38.9581, -85.8894), "council bluffs": (41.2619, -95.8608), "hebron": (41.3247, -87.2039), "daleville": (40.1220, -85.5508), "lake village": (41.1297, -87.4484), "carlisle": (38.9609, -87.3978), "taylorsville": (39.3989, -85.9464), "highland": (41.5531, -87.4526), "portage": (41.5998, -87.1864), "bridgeport": (43.3592, -83.8827), "woodburn": (41.1264, -84.8630)},
    "IA": {"des moines": (41.5868, -93.6250), "cedar rapids": (41.9779, -91.6656), "davenport": (41.5236, -90.5776), "sioux city": (42.4999, -96.4003), "iowa city": (41.6611, -91.5302), "waterloo": (42.4928, -92.3426), "council bluffs": (41.2619, -95.8608), "ames": (42.0347, -93.6200), "west des moines": (41.5772, -93.7115), "dubuque": (42.5006, -90.6646), "gothenburg": (40.9258, -100.1599), "clear lake": (43.1375, -93.3788), "latimer": (42.7680, -93.3746), "rock port": (40.4114, -95.5152), "atkinson": (42.5344, -98.9773), "stuart": (41.5011, -94.3136), "ogallala": (41.1280, -101.7196), "milford": (43.3286, -95.1555), "north liberty": (41.7497, -91.5994), "harrisburg": (43.4297, -96.6981)},
    "KS": {"wichita": (37.6872, -97.3301), "overland park": (38.9822, -94.6708), "kansas city": (39.1141, -94.6275), "olathe": (38.8814, -94.8191), "topeka": (39.0473, -95.6752), "lawrence": (38.9717, -95.2353), "shawnee": (38.9845, -94.7174), "manhattan": (39.1836, -96.5717), "salina": (38.8403, -97.6114), "hays": (38.8794, -99.3267), "dodge city": (37.7528, -100.0171), "cherryvale": (37.2697, -95.5514), "matfield green": (38.1450, -96.5466)},
    "KY": {"louisville": (38.2527, -85.7585), "lexington": (38.0406, -84.5037), "bowling green": (36.9685, -86.4808), "owensboro": (37.7719, -87.1111), "covington": (39.0837, -84.5086), "hopkinsville": (36.8656, -87.4886), "richmond": (37.7479, -84.2947), "florence": (38.9989, -84.6266), "henderson": (37.8362, -87.5900), "elizabethtown": (37.6940, -85.8591), "mount vernon": (37.3534, -84.3327), "seymour": (38.9581, -85.8894), "hephzibah": (33.3090, -82.0957)},
    "LA": {"new orleans": (29.9511, -90.0715), "baton rouge": (30.4515, -91.1871), "shreveport": (32.5252, -93.7502), "metairie": (29.9946, -90.1534), "lafayette": (30.2241, -92.0198), "lake charles": (30.2266, -93.2174), "kenner": (29.9941, -90.2417), "bossier city": (32.5160, -93.7321), "monroe": (32.5093, -92.1193), "alexandria": (31.3113, -92.4452), "port allen": (30.3877, -91.2029), "duson": (30.2305, -92.1918), "denham springs": (30.4835, -90.9573), "west memphis": (35.1465, -90.1848), "ruston": (32.5232, -92.6382), "laredo": (27.5064, -99.5075)},
    "ME": {"portland": (43.6591, -70.2568), "lewiston": (44.1004, -70.2148), "bangor": (44.8016, -68.7712), "south portland": (43.6415, -70.2409), "auburn": (44.0978, -70.2312), "liberty": (44.3681, -69.3289)},
    "MD": {"baltimore": (39.2904, -76.6122), "columbia": (39.2037, -76.8610), "germantown": (39.1732, -77.2716), "silver spring": (38.9907, -77.0261), "waldorf": (38.6243, -76.9194), "glen burnie": (39.1626, -76.6277), "ellicott city": (39.2676, -76.7983), "dundalk": (39.2715, -76.5235), "rockville": (39.0840, -77.1528), "bethesda": (38.9807, -77.1003), "grantsville": (39.7001, -79.1510)},
    "MA": {"boston": (42.3601, -71.0589), "worcester": (42.2626, -71.8023), "springfield": (42.1015, -72.5898), "lowell": (42.6334, -71.3162), "cambridge": (42.3736, -71.1097), "new bedford": (41.6362, -70.9342), "brockton": (42.0834, -71.0184), "quincy": (42.2529, -71.0023), "lynn": (42.4668, -70.9495), "fall river": (41.7015, -71.1550), "sturbridge": (42.1084, -72.0798)},
    "MI": {"detroit": (42.3314, -83.0458), "grand rapids": (42.9634, -85.6681), "warren": (42.4775, -83.0277), "sterling heights": (42.5803, -83.0302), "ann arbor": (42.2808, -83.7430), "lansing": (42.7325, -84.5555), "flint": (43.0125, -83.6875), "dearborn": (42.3223, -83.1763), "livonia": (42.3684, -83.3527), "troy": (42.6064, -83.1498), "westland": (42.3242, -83.4002), "kalamazoo": (42.2917, -85.5872), "saginaw": (43.4195, -83.9508), "pontiac": (42.6389, -83.2910), "taylor": (42.2406, -83.2697), "bridgeport": (43.3592, -83.8827), "monroe": (41.9162, -83.3977), "romulus": (42.2225, -83.3966)},
    "MN": {"minneapolis": (44.9778, -93.2650), "saint paul": (44.9537, -93.0900), "rochester": (44.0121, -92.4802), "duluth": (46.7867, -92.1005), "bloomington": (44.8408, -93.3438), "brooklyn park": (45.0941, -93.3752), "plymouth": (45.0105, -93.4555), "lakeville": (44.6497, -93.2427), "maple grove": (45.0725, -93.4557), "eagan": (44.8041, -93.1669), "andover": (45.2330, -93.3330), "milford": (44.6614, -93.6563)},
    "MS": {"jackson": (32.2988, -90.1848), "gulfport": (30.3674, -89.0928), "southaven": (34.9893, -89.9870), "hattiesburg": (31.3271, -89.2903), "biloxi": (30.3960, -88.8853), "meridian": (32.3643, -88.7037), "ocean springs": (30.4113, -88.8278), "toomsuba": (32.4982, -88.4875), "richland": (32.2393, -90.1573)},
    "MO": {"kansas city": (39.0997, -94.5786), "saint louis": (38.6270, -90.1994), "springfield": (37.2090, -93.2923), "columbia": (38.9517, -92.3341), "independence": (39.0911, -94.4155), "lee's summit": (38.9108, -94.3827), "o'fallon": (38.8106, -90.6998), "st. joseph": (39.7675, -94.8467), "st. charles": (38.7881, -90.4974), "blue springs": (39.0170, -94.2816), "rock port": (40.4114, -95.5152)},
    "MT": {"billings": (45.7833, -108.5007), "missoula": (46.8721, -113.9940), "great falls": (47.4941, -111.2833), "bozeman": (45.6770, -111.0429), "butte": (46.0038, -112.5348), "helena": (46.5958, -112.0270), "kalispell": (48.1920, -114.3168), "havre": (48.5500, -109.6836), "moore": (46.9796, -109.7003), "baker city": (44.7749, -117.8344)},
    "NE": {"omaha": (41.2565, -95.9345), "lincoln": (40.8136, -96.7026), "bellevue": (41.1544, -95.9146), "grand island": (40.9250, -98.3420), "kearney": (40.6993, -99.0817), "fremont": (41.4333, -96.4981), "hastings": (40.5861, -98.3887), "north platte": (41.1239, -100.7654), "norfolk": (42.0280, -97.4170), "columbus": (41.4297, -97.3687), "gothenburg": (40.9258, -100.1599), "ogallala": (41.1280, -101.7196), "alliance": (42.1014, -102.8737), "atkinson": (42.5344, -98.9773), "tecumseh": (40.3650, -96.1861), "milford": (40.7706, -97.0528)},
    "NV": {"las vegas": (36.1699, -115.1398), "henderson": (36.0395, -114.9817), "reno": (39.5296, -119.8138), "north las vegas": (36.1989, -115.1175), "sparks": (39.5349, -119.7527), "carson city": (39.1638, -119.7674)},
    "NH": {"manchester": (42.9956, -71.4548), "nashua": (42.7654, -71.4676), "concord": (43.2081, -71.5376), "derry": (42.8812, -71.3273), "dover": (43.1979, -70.8737), "rochester": (43.3043, -70.9761)},
    "NJ": {"newark": (40.7357, -74.1724), "jersey city": (40.7178, -74.0431), "paterson": (40.9168, -74.1719), "elizabeth": (40.6640, -74.2107), "trenton": (40.2170, -74.7429), "camden": (39.9259, -75.1196), "clifton": (40.8584, -74.1638), "columbia": (40.9279, -74.9991), "franklinville": (39.6154, -75.0605)},
    "NM": {"albuquerque": (35.0844, -106.6504), "las cruces": (32.3199, -106.7637), "rio rancho": (35.2328, -106.6630), "santa fe": (35.6870, -105.9378), "roswell": (33.3943, -104.5230), "farmington": (36.7281, -108.2087), "clovis": (34.4048, -103.2052), "hobbs": (32.7026, -103.1360), "alamogordo": (32.8995, -105.9603), "carlsbad": (32.4207, -104.2288), "guymon": (36.6828, -101.4816), "las vegas": (35.5939, -105.2236), "flora vista": (36.7714, -107.9875), "portales": (34.1873, -103.3327), "lovington": (32.9440, -103.3499), "eunice": (32.4379, -103.1599), "catarina": (28.3561, -99.6340), "pecos": (31.4229, -103.4932)},
    "NY": {"new york city": (40.7128, -74.0060), "buffalo": (42.8864, -78.8784), "rochester": (43.1566, -77.6088), "yonkers": (40.9312, -73.8988), "syracuse": (43.0481, -76.1474), "albany": (42.6526, -73.7562), "new rochelle": (40.9115, -73.7824), "mount vernon": (40.9126, -73.8371), "schenectady": (42.8142, -73.9396), "utica": (43.1009, -75.2327), "binghamton": (42.0987, -75.9180), "gansevoort": (43.2273, -73.6579), "rome": (43.2128, -75.4557)},
    "NC": {"charlotte": (35.2271, -80.8431), "raleigh": (35.7796, -78.6382), "greensboro": (36.0726, -79.7920), "durham": (35.9940, -78.8986), "winston-salem": (36.0999, -80.2442), "fayetteville": (35.0527, -78.8784), "cary": (35.7915, -78.7811), "wilmington": (34.2257, -77.9447), "high point": (35.9557, -80.0053), "concord": (35.4088, -80.5795), "lexington": (35.8243, -80.2534), "salisbury": (35.6710, -80.4737), "flat rock": (35.2713, -82.4435)},
    "ND": {"fargo": (46.8772, -96.7898), "bismarck": (46.8083, -100.7837), "grand forks": (47.9253, -97.0329), "minot": (48.2325, -101.2963), "west fargo": (46.8749, -96.8998), "sterling": (46.8333, -100.2333), "pembina": (48.9644, -97.2428), "hankinson": (46.0722, -96.8997), "moorcroft": (44.2636, -104.9475)},
    "OH": {"columbus": (39.9612, -82.9988), "cleveland": (41.4993, -81.6944), "cincinnati": (39.1031, -84.5120), "toledo": (41.6528, -83.5379), "akron": (41.0814, -81.5190), "dayton": (39.7589, -84.1916), "parma": (41.3845, -81.7229), "canton": (40.7989, -81.3784), "youngstown": (41.0998, -80.6495), "lorain": (41.4523, -82.1824), "hamilton": (39.3995, -84.5613), "springfield": (39.9242, -83.8088), "kettering": (39.6895, -84.1688), "elyria": (41.3684, -82.1074), "perrysburg": (41.5578, -83.6274), "seville": (41.0098, -81.8651), "hebron": (40.0106, -82.4735), "sardinia": (39.0056, -83.8113), "ellenton": (27.5253, -82.5237), "bridgeport": (40.0706, -80.7481), "north lima": (40.9842, -80.6437), "canton": (40.7989, -81.3784)},
    "OK": {"oklahoma city": (35.4676, -97.5164), "tulsa": (36.1540, -95.9928), "norman": (35.2226, -97.4395), "broken arrow": (36.0526, -95.7908), "lawton": (34.6036, -98.3959), "edmond": (35.6528, -97.4781), "moore": (35.3395, -97.4867), "midwest city": (35.4495, -97.3967), "enid": (36.3956, -97.8784), "stillwater": (36.1156, -97.0584), "big cabin": (36.5395, -95.2203), "choctaw": (35.4973, -97.2717), "oklahoma city": (35.4676, -97.5164), "latimer": (34.7698, -95.8692), "guymon": (36.6828, -101.4816), "atoka": (34.3793, -96.1283), "kiowa": (34.7221, -95.9050)},
    "OR": {"portland": (45.5051, -122.6750), "eugene": (44.0521, -123.0868), "salem": (44.9429, -123.0351), "gresham": (45.5023, -122.4306), "hillsboro": (45.5229, -122.9898), "beaverton": (45.4871, -122.8037), "bend": (44.0582, -121.3153), "medford": (42.3265, -122.8756), "springfield": (44.0462, -123.0220), "corvallis": (44.5646, -123.2620), "baker city": (44.7749, -117.8344), "nampa": (43.5407, -116.5635)},
    "PA": {"philadelphia": (39.9526, -75.1652), "pittsburgh": (40.4406, -79.9959), "allentown": (40.6023, -75.4714), "erie": (42.1292, -80.0851), "reading": (40.3356, -75.9269), "scranton": (41.4090, -75.6624), "bethlehem": (40.6259, -75.3705), "lancaster": (40.0379, -76.3055), "harrisburg": (40.2732, -76.8839), "york": (39.9626, -76.7277), "ruther glen": (38.0268, -77.4879)},
    "RI": {"providence": (41.8240, -71.4128), "cranston": (41.7798, -71.4373), "warwick": (41.7001, -71.4162), "pawtucket": (41.8787, -71.3823), "woonsocket": (42.0029, -71.5148)},
    "SC": {"columbia": (34.0007, -81.0348), "charleston": (32.7765, -79.9311), "north charleston": (32.8546, -79.9748), "mount pleasant": (32.8323, -79.8284), "rock hill": (34.9249, -81.0251), "greenville": (34.8526, -82.3940), "summerville": (33.0185, -80.1756), "goose creek": (32.9810, -80.0328), "hilton head island": (32.2163, -80.7526), "sumter": (33.9204, -80.3412), "orangeburg": (33.4918, -80.8603), "gilbert": (33.9162, -81.3954), "truck stop 44": (33.9162, -81.3954), "darlington": (34.2996, -79.8761), "inman": (35.0482, -82.0893), "conway": (33.8360, -79.0478)},
    "SD": {"sioux falls": (43.5446, -96.7311), "rapid city": (44.0805, -103.2310), "aberdeen": (45.4647, -98.4865), "brookings": (44.3114, -96.7984), "watertown": (44.8994, -97.1147), "mitchell": (43.7094, -98.0292), "moorcroft": (44.2636, -104.9475), "harrisburg": (43.4297, -96.6981)},
    "TN": {"memphis": (35.1495, -90.0490), "nashville": (36.1627, -86.7816), "knoxville": (35.9606, -83.9207), "chattanooga": (35.0456, -85.3097), "clarksville": (36.5298, -87.3595), "murfreesboro": (35.8456, -86.3903), "franklin": (35.9251, -86.8689), "jackson": (35.6145, -88.8139), "johnson city": (36.3134, -82.3535), "bartlett": (35.2045, -89.8742), "heiskell": (36.1700, -84.0847), "seymour": (35.8618, -83.7396)},
    "TX": {"houston": (29.7604, -95.3698), "san antonio": (29.4241, -98.4936), "dallas": (32.7767, -96.7970), "austin": (30.2672, -97.7431), "fort worth": (32.7555, -97.3308), "el paso": (31.7619, -106.4850), "arlington": (32.7357, -97.1081), "corpus christi": (27.8006, -97.3964), "plano": (33.0198, -96.6989), "lubbock": (33.5779, -101.8552), "laredo": (27.5064, -99.5075), "irving": (32.8141, -96.9489), "garland": (32.9126, -96.6389), "amarillo": (35.2220, -101.8313), "grand prairie": (32.7459, -97.0208), "mckinney": (33.1972, -96.6397), "killeen": (31.1171, -97.7278), "midland": (31.9973, -102.0779), "mesquite": (32.7668, -96.5992), "nacogdoches": (31.6035, -94.6552), "big cabin": (36.5395, -95.2203), "jacksonville": (31.9640, -95.2708), "ennis": (32.3293, -96.6252), "waco": (31.5493, -97.1467), "bowie": (33.5598, -97.8478), "texarkana": (33.4251, -94.0477), "lorena": (31.3838, -97.2142), "converse": (29.5163, -98.3094), "horseshoe bay": (30.5416, -98.3597), "san augustine": (31.5049, -94.1105), "corrigan": (30.9993, -94.8255), "catarina": (28.3561, -99.6340), "bogata": (33.4685, -95.2138), "pecos": (31.4229, -103.4932), "pampa": (35.5364, -100.9609), "rock springs": (41.5872, -107.2021)},
    "UT": {"salt lake city": (40.7608, -111.8910), "west valley city": (40.6916, -112.0010), "provo": (40.2338, -111.6585), "west jordan": (40.6097, -111.9391), "orem": (40.2969, -111.6946), "sandy": (40.5649, -111.8389), "ogden": (41.2230, -111.9738), "st. george": (37.0965, -113.5684), "layton": (41.0602, -111.9711), "willard": (41.4083, -112.0391)},
    "VA": {"virginia beach": (36.8529, -75.9780), "norfolk": (36.8508, -76.2859), "chesapeake": (36.7682, -76.2875), "richmond": (37.5407, -77.4360), "newport news": (37.0871, -76.4730), "alexandria": (38.8048, -77.0469), "hampton": (37.0299, -76.3452), "roanoke": (37.2710, -79.9414), "portsmouth": (36.8354, -76.2983), "suffolk": (36.7282, -76.5836), "mount jackson": (38.7440, -78.6406), "ruther glen": (38.0268, -77.4879)},
    "VT": {"burlington": (44.4759, -73.2121), "south burlington": (44.4670, -73.1710), "rutland": (43.6106, -72.9726), "barre": (44.1970, -72.5018), "montpelier": (44.2601, -72.5754)},
    "WA": {"seattle": (47.6062, -122.3321), "spokane": (47.6588, -117.4260), "tacoma": (47.2529, -122.4443), "vancouver": (45.6387, -122.6615), "bellevue": (47.6101, -122.2015), "kent": (47.3809, -122.2348), "everett": (47.9790, -122.2021), "renton": (47.4799, -122.2171), "spokane valley": (47.6732, -117.2394), "kirkland": (47.6815, -122.2087)},
    "WV": {"charleston": (38.3498, -81.6326), "huntington": (38.4192, -82.4452), "morgantown": (39.6295, -79.9559), "parkersburg": (39.2667, -81.5615), "wheeling": (40.0640, -80.7209)},
    "WI": {"milwaukee": (43.0389, -87.9065), "madison": (43.0731, -89.4012), "green bay": (44.5133, -88.0133), "kenosha": (42.5847, -87.8212), "racine": (42.7261, -87.7829), "appleton": (44.2619, -88.4154), "waukesha": (43.0117, -88.2315), "oshkosh": (44.0247, -88.5426), "eau claire": (44.8113, -91.4985), "janesville": (42.6828, -89.0187), "tomah": (43.9744, -90.5043), "sterling": (41.7892, -89.6962), "bridgman": (41.9431, -86.5583), "moorcroft": (44.2636, -104.9475), "baldwin": (44.9669, -92.3796), "barron": (45.4019, -91.8490), "cadott": (44.9469, -91.1477), "lake zurich": (42.1942, -88.0878), "hartland": (43.1064, -88.3398), "mondovi": (44.5669, -91.6718)},
    "WY": {"cheyenne": (41.1400, -104.8202), "casper": (42.8501, -106.3252), "laramie": (41.3114, -105.5911), "gillette": (44.2911, -105.5021), "rock springs": (41.5872, -107.2021), "sheridan": (44.7972, -106.9562), "moorcroft": (44.2636, -104.9475), "coffee cup": (44.2636, -104.9475)},
}

# ---------------------------------------------------------------------------
# Spatial grid index for fast range queries
# ---------------------------------------------------------------------------

class SpatialGridIndex:
    """
    Simple grid-based spatial index.
    Divides the US into ~0.5° cells, each holding a list of station indices.
    O(1) average-case for radius queries.
    """

    CELL_SIZE = 0.5  # degrees

    def __init__(self):
        self._grid: dict[tuple, list[int]] = defaultdict(list)
        self._stations: list[Station] = []

    def _cell(self, lat: float, lng: float) -> tuple:
        return (
            int(lat / self.CELL_SIZE),
            int(lng / self.CELL_SIZE),
        )

    def build(self, stations: list[Station]):
        self._stations = stations
        self._grid.clear()
        for i, s in enumerate(stations):
            if s.lat and s.lng:
                self._grid[self._cell(s.lat, s.lng)].append(i)
        logger.info(f"Spatial index built: {len(stations)} stations, {len(self._grid)} cells")

    def query_radius(self, lat: float, lng: float, radius_miles: float) -> list[Station]:
        """Return all stations within radius_miles of (lat, lng)."""
        cell_radius = math.ceil(radius_miles / (self.CELL_SIZE * 69))
        cx, cy = self._cell(lat, lng)
        results = []
        seen = set()
        for dx in range(-cell_radius, cell_radius + 1):
            for dy in range(-cell_radius, cell_radius + 1):
                cell = (cx + dx, cy + dy)
                for i in self._grid.get(cell, []):
                    if i not in seen:
                        seen.add(i)
                        s = self._stations[i]
                        if haversine(lat, lng, s.lat, s.lng) <= radius_miles:
                            results.append(s)
        return results


# ---------------------------------------------------------------------------
# Global station store (loaded once at startup)
# ---------------------------------------------------------------------------

class StationStore:
    """Thread-safe singleton for the loaded station dataset."""

    def __init__(self):
        self._stations: list[Station] = []
        self._spatial_index = SpatialGridIndex()
        self._loaded = False
        self._lock = threading.Lock()

    def load(self, csv_path: Path):
        with self._lock:
            if self._loaded:
                return
            self._stations = self._load_csv(csv_path)
            self._spatial_index.build(self._stations)
            self._loaded = True
            logger.info(f"Station store ready: {len(self._stations)} stations loaded")

    @property
    def is_loaded(self):
        return self._loaded

    @property
    def count(self):
        return len(self._stations)

    def _load_csv(self, csv_path: Path) -> list[Station]:
        """
        Parse CSV and geocode each station using the embedded city lookup.
        Deduplicates by (opis_id, city, state) keeping the lowest price entry.
        """
        raw: dict[tuple, Station] = {}

        with open(csv_path, newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    opis_id = int(row['OPIS Truckstop ID'].strip())
                    city_raw = row['City'].strip()
                    state = row['State'].strip().upper()
                    price = float(row['Retail Price'].strip())
                    city_lower = city_raw.lower()

                    key = (opis_id, city_lower, state)

                    # Keep lowest price for duplicate entries
                    if key in raw and raw[key].price <= price:
                        continue

                    # Geocode via city lookup
                    lat, lng = self._geocode(city_lower, state)
                    if lat == 0.0 and lng == 0.0:
                        continue  # Skip stations we can't place

                    station = Station(
                        opis_id=opis_id,
                        name=row['Truckstop Name'].strip(),
                        address=row['Address'].strip(),
                        city=city_raw,
                        state=state,
                        rack_id=int(row['Rack ID'].strip()),
                        price=price,
                        lat=lat,
                        lng=lng,
                    )
                    raw[key] = station

                except (ValueError, KeyError) as e:
                    logger.debug(f"Skipping malformed row: {e}")
                    continue

        stations = list(raw.values())
        logger.info(f"Loaded {len(stations)} unique stations from {csv_path.name}")
        return stations

    def _geocode(self, city_lower: str, state: str) -> tuple[float, float]:
        """Resolve city/state to (lat, lng) using embedded lookup."""
        state_cities = US_CITIES.get(state, {})
        coords = state_cities.get(city_lower)
        if coords:
            return coords

        # Fuzzy match: try partial city name
        for city_key, coords in state_cities.items():
            if city_lower in city_key or city_key in city_lower:
                return coords

        return (0.0, 0.0)

    def find_stations_near_route(
        self,
        polyline: list[list[float]],
        corridor_miles: float = 5.0,
    ) -> list[Station]:
        """
        Return all stations within corridor_miles of the route polyline,
        with their route_distance_miles set.
        """
        from .optimizer import project_station_onto_route

        # Compute bounding box of route
        lats = [p[0] for p in polyline]
        lngs = [p[1] for p in polyline]
        bbox_stations = self._spatial_index.query_radius(
            lat=sum(lats) / len(lats),
            lng=sum(lngs) / len(lngs),
            radius_miles=max(
                haversine(min(lats), min(lngs), max(lats), max(lngs)) / 2 + corridor_miles,
                corridor_miles + 10
            )
        )

        result = []
        for station in bbox_stations:
            dist = project_station_onto_route(station, polyline, max_corridor_miles=corridor_miles)
            if dist is not None:
                s = Station(**{**station.__dict__, 'route_distance_miles': dist})
                result.append(s)

        return result


# Singleton instance
station_store = StationStore()
