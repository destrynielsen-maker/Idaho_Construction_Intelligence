from .collectors.bonneville import LANDING as BONNEVILLE_HEARINGS
from .collectors.bonner_planning_reviewed import LANDING as BONNER_CASE
from .collectors.elmore_county import LANDING as ELMORE_PLANNING
from .collectors.idaho_falls import LAYER_URL as IDAHO_FALLS_LAYER
from .collectors.ketchum import LANDING as KETCHUM_REPORTS
from .collectors.kootenai_reviewed import PORTAL as KOOTENAI_IMS
from .collectors.coeur_cases import INDEX as CDA_INDEX
from .collectors.rexburg import LANDING as REXBURG_AGENDAS
from .collectors.caldwell_reviewed import ARCHIVE_URL as CALDWELL_BUILDING_REPORTS
from .collectors.fruitland_reviewed import ARCHIVE_URL as FRUITLAND_ARCHIVE
from .collectors.mccall import LANDING as MCCALL_PLANNING
from .collectors.driggs import INDEX as DRIGGS_PLANNING
from .collectors.valley_county import LANDING as VALLEY_PLANNING

SOURCES = [
 {'market':'Bonner County','grade':'A reviewed planning case','mode':'manual-review','url':BONNER_CASE,'use':'Coverage limited to the reviewed Golden Tee Estates preliminary plat and appeal chronology.'},
 {'market':'Bonneville County','grade':'A published planning hearings','mode':'automated-planning','url':BONNEVILLE_HEARINGS,'use':'Current county preliminary plat and rezoning agenda case IDs in Permit Progress'},
 {'market':'McCall','grade':'A City planning agenda','mode':'automated-pdf','url':MCCALL_PLANNING,'use':'City planning case IDs and docket observations within City limits in Permit Progress'},
 {'market':'Elmore County','grade':'A current planning agenda','mode':'automated-pdf','url':ELMORE_PLANNING,'use':'County agenda case IDs and meeting schedules in Permit Progress; current bulletin with retained history and partial archive coverage'},
 {'market':'Rexburg','grade':'A Council planning agendas','mode':'automated-planning','url':REXBURG_AGENDAS,'use':'Official City Council agenda listings for site-specific planning case IDs in Permit Progress; separate from structural issuance'},
 {'market':'Valley County','grade':'A planning agenda','mode':'automated-report','url':VALLEY_PLANNING,'use':'County Planning and Zoning Commission agenda case IDs and meeting observations in Permit Progress'},
 {'market':'Ketchum','grade':'A applications','mode':'automated-pdf','url':KETCHUM_REPORTS,'use':'City application completion dates for primary buildings, in Permit Progress'},
 {'market':'Meridian','grade':'A+','mode':'automated-report','url':'https://about.meridiancity.org/community-development/building/construction-reports/','use':'Weekly construction reports'},
 {'market':'Nampa','grade':'A+','mode':'automated-report','url':'https://www.cityofnampa.us/427/Permit-Reports','use':'Weekly permit activity and commercial review status'},
 {'market':"Coeur d'Alene",'grade':'A+','mode':'automated-pdf','url':'https://building.cdaid.org/Reports/IssuedPermits','use':'City 45-day issued permit report; form submission returns a PDF'},
 {'market':"Coeur d'Alene reviewed cases",'grade':'A reviewed issue dates','mode':'manual-review','url':'https://building.cdaid.org/Reports/IssuedPermits','use':'23 historical building cases individually confirmed, July 30 through September 25, 2026. Partial selection only.'},
 {'market':"Coeur d'Alene dwelling cases",'grade':'A partial','mode':'automated-gis','url':CDA_INDEX,'use':'City-issued detached homes with garages discovered through County Assessor filings and verified on individual City cases.'},
 {'market':'Kootenai County','grade':'A+','mode':'automated-pdf','url':'https://kcgov.us/Archive/44','use':'Weekly county building permit archive'},
 {'market':'Kootenai County iMS','grade':'A reviewed issue dates','mode':'manual-review','url':KOOTENAI_IMS,'use':'Seven reviewed County-issued detached homes on December 2, 14 and 15, 2026.'},
 {'market':'Kootenai County historical iMS','grade':'A reviewed issue dates','mode':'manual-review','url':KOOTENAI_IMS,'use':'November 26 through December 13, 2026. Twelve detached homes and three storage buildings. Two previously reviewed December 2 homes are retained separately.'},
 {'market':'Kootenai County iMS daily','grade':'A issued register','mode':'automated-report','url':KOOTENAI_IMS,'use':'Rolling three-day Date Issued export and direct case links for new detached homes and selected commercial structures in Permit Progress.'},
 {'market':'Hayden','grade':'A','mode':'automated-pdf','url':'https://www.haydenid.gov/departments/building/index.php','use':'City monthly issued permit reports for explicit new single-family dwellings, townhomes and commercial buildings'},
 {'market':'Boise','grade':'A+ early lead','mode':'automated-gis','url':'https://services1.arcgis.com/WHM6qC35aMtyAAlN/ArcGIS/rest/services/Development_Tracker_Open_Data/FeatureServer/0','use':'Daily active planning/development tracker; early project leads before building permit issuance'},
 {'market':'Boise Issued Building Permits','grade':'A+','mode':'automated-portal','url':'https://permits.cityofboise.org/CitizenAccess/Cap/CapHome.aspx?module=Building','use':'Anonymous City of Boise Accela search for issued 402-404 residential, 502 commercial and 506 multifamily building permits; detail pages provide authoritative issue date, valuation, contractor, units and building area'},
 {'market':'Ada County Building Applications','grade':'A','mode':'automated-gis','url':'https://gisprodapi.adacounty.id.gov/arcgis/rest/services/DevelopmentServices/Planning_and_Building/MapServer/0','use':'Unincorporated county building applications for permit progress; official received dates and source statuses'},
 {'market':'Eagle','grade':'A','mode':'automated-report','url':'https://lf.cityofeagle.org/WebLink/Browse.aspx?id=100694&dbid=0&repo=CityofEagle','use':'Public weekly issued reports; explicit new buildings, contractor field, source report links and partial-count diagnostics'},
 {'market':'Eagle Laserfiche','grade':'A','mode':'backfill-report','url':'https://lf.cityofeagle.org/WebLink/?dbid=0&repo=CityofEagle','use':'Official weekly permit report repository for historical/backfill research'},
 {'market':'Canyon County','grade':'A+ early lead','mode':'automated-gis','url':'https://maps.canyonco.org/arcgisserver/rest/services/DSD/Building_Permits_NEW_2023/FeatureServer/1','use':'Current active building-permit applications; received date, status, approval state, project, contractor and valuation'},
 {'market':'Canyon County Planning','grade':'A+ early lead','mode':'planning','url':'https://www.canyoncounty.id.gov/elected-officials/commissioners/development-services/dsd-gis/','use':'Planning & zoning application tracker'},
 {'market':'Caldwell','grade':'A+ early lead','mode':'automated-planning','url':'https://compassidaho.org/development-review-checklists-2026/','use':'Official COMPASS development-review feed filtered to City of Caldwell projects; early planning/development opportunities'},
 {'market':'Caldwell City reviewed planning','grade':'A reviewed design reviews and plats','mode':'manual-review','url':CALDWELL_BUILDING_REPORTS,'use':'Partial October 2026 review of four City design reviews and seven City plat cases. Scheduled runs replay reviewed planning evidence.'},
 {'market':'Caldwell Citizenserve','grade':'B manual-detail','mode':'rep-research','url':'https://www2.citizenserve.com/Portal/PortalController?Action=showSearchPage&ctzPagePrefix=Portal_&type=Permit&installationID=263','use':'Official City permit detail lookup; unattended search POST returns HTTP 401 on GitHub Actions'},
 {'market':'Caldwell Building Reports','grade':'A reviewed archive','mode':'manual-review','url':CALDWELL_BUILDING_REPORTS,'use':'Reviewed November 2026 detached homes, separate townhomes and 24 secondary building-work issues. Partial edition. Scheduled runs replay the reviewed records. The City host has returned HTTP 403 to GitHub Actions.'},
 {'market':'Star','grade':'B','mode':'rep-research','url':'https://www.staridaho.org/departments/building/','use':'Search existing permits'},
 {'market':'Middleton','grade':'B','mode':'rep-research','url':'https://www4.citizenserve.com/Portal/PortalController?Action=showHomePage&ctzPagePrefix=Portal_&installationID=242&original_contactID=0&original_iid=0','use':'Building permit portal'},
 {'market':'Post Falls','grade':'A+','mode':'automated-gis','url':'https://gis.postfalls.gov/server/rest/services/Building_Permits/FeatureServer/17','use':'Official rolling issued building-permit GIS with permit number, issued date, valuation, work type, building type, address and status; ground-up SFR, duplex/townhouse/multifamily and commercial only'},
 {'market':'Post Falls','grade':'A','mode':'automated-report','url':'https://postfalls.gov/175/Building','use':'City monthly issued primary building exports for residential, commercial and multifamily permits; independent of GIS refreshes'},
 {'market':'Post Falls OpenGov','grade':'B+','mode':'rep-research','url':'https://postfallsid.portal.opengov.com/','use':'Building/planning/engineering project research'},
 {'market':'Twin Falls','grade':'A','mode':'automated-pdf','url':'https://www.tfid.org/Archive/48','use':'City monthly issued permit reports for explicit detached new single-family dwellings'},
 {'market':'Twin Falls','grade':'A','mode':'automated-gis','url':'https://www.tfid.org/214/Building-Permit-Information','use':'Cityworks previous-month issued buildings; current month limited to open commercial and multifamily permits'},
 {'market':'Jerome','grade':'A','mode':'automated-pdf','url':'https://ci.jerome.id.us/353/Permit-Reports','use':'City monthly issued permit reports for explicit new single-family dwellings and full commercial or industrial buildings'},
 {'market':'Pocatello','grade':'B+','mode':'rep-research','url':'https://poca.csqrcloud.com/community-etrakit/','use':'Permit/project/contractor/map search'},
 {'market':'Idaho Falls','grade':'B','mode':'rep-research','url':'https://cw.idahofalls.gov/','use':'Cityworks permit/project research'},
 {'market':'Idaho Falls Issued Building Permits','grade':'A','mode':'automated-gis','url':IDAHO_FALLS_LAYER,'use':'City-issued residential and commercial new-building permits with official issue dates; subtype evidence controls housing feed classification'},
 {'market':'Garden City','grade':'A','mode':'automated-report','url':'https://gardencityidaho.org/departments/development-services/activity-reports/','use':'Issued CSV records for explicit new commercial and single-family construction'},
 {'market':'Fruitland','grade':'A reviewed archive','mode':'manual-review','url':FRUITLAND_ARCHIVE,'use':'Reviewed City October and November 2026 issued reports for new detached homes and commercial buildings'},
 {'market':'Hailey','grade':'A','mode':'automated-pdf','url':'https://haileycityhall.org/community-development/building-services/building-inspections-permit-reports/','use':'Detailed monthly reports with explicit issue date and new-building permit type'},
 {'market':'Blackfoot','grade':'A','mode':'automated-pdf','url':'https://www.cityofblackfoot.org/461/Monthly-Building-Permit-Reports','use':'Explicit detached new homes from city-issued reports; twin-home and accessory records require review'},
 {'market':'Moscow','grade':'A','mode':'automated-pdf','url':'https://www.ci.moscow.id.us/Archive.aspx?AMID=39','use':'City-issued new single-family and commercial building records'},
 {'market':'Bannock County','grade':'A','mode':'automated-pdf','url':'https://www.bannockcounty.gov/planning/','use':'County-issued explicit new single-family dwellings; separate municipal permits omitted'},
 {'market':'Bingham County','grade':'A','mode':'automated-pdf','url':'https://www.binghamid.gov/BuildingPermitActivityReports','use':'Issued residential and commercial building permits for Permit Progress; project subtype requires separate evidence'},
 {'market':'Emmett','grade':'A','mode':'automated-pdf','url':'https://www.cityofemmett.org/building-permits-issued','use':'City monthly new-home building approvals for Permit Progress, with explicit approval dates'},
 {'market':'Jefferson County','grade':'A','mode':'automated-pdf','url':'https://www.jcgov.us/571/Monthly-Building-Statistic-Reports','use':'County-administered structural building application receipts, including selected Menan and Lewisville records'},
 {'market':'Victor','grade':'A','mode':'automated-planning','url':'https://victoridaho.gov/departments/planning-building/pending-applications-projects','use':'City land-use and subdivision case status in Permit Progress; official event dates are unavailable'},
 {'market':'Driggs','grade':'A','mode':'automated-planning','url':DRIGGS_PLANNING,'use':'City project IDs and selected official planning status updates. The project index does not supply a complete official activity window.'},
 {'market':'Twin Falls County','grade':'A issued preview','mode':'rep-report','url':'https://twinfallscounty.org/building_department/monthly_permits/','use':'Known issued PDFs are accessible; monthly report index returns HTTP 406 from GitHub Actions'},
 {'market':'Kuna','grade':'B manual-detail','mode':'rep-report','url':'https://www.kunacity.id.gov/242/Building-Permit-Reports','use':'Monthly permit reports; confirm authoritative issue date and status before automation'},
 {'market':'Teton County, ID','grade':'B manual-detail','mode':'rep-report','url':'https://tetoncountyidaho.gov/departments/building_department/monthly_permit_reports.php','use':'Monthly permit data; confirm issuance and distinguish county permits from municipality rows'},
]
