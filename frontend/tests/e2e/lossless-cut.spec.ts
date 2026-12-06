import {expect, test, type Page} from "@playwright/test";
import {healthyBackendFixture, installFakeBackend} from "../fixtures/fake-backend";
import type {CutPlanPreview, CutPlanRequest, CutPlanPayload} from "../../src/backend/cutting-types";
import type {BackendResult, DataPayload, PlanRequest} from "../../src/backend/types";

const time = (seconds: number) => ({ticks:String(Math.round(seconds*10)),time_base_num:1,time_base_den:10});
const source = "C:/videos/Morning ride.mp4";
const plan: CutPlanPreview = {
  operation:"cut",precision:"keyframes",container:"mp4",include_audio:true,
  output_path:"C:/videos/Morning ride_cut.mp4",exported_duration:time(11.9),estimated_bytes:13000000,
  fingerprint:"a".repeat(64),issues:[],exact_available:false,exact_reason:"Exact cutting is not available yet.",unverified:[],tracks:[],chapter_count:0,
  source_identity:{path:source,size:15000000,mtime_ns:"1",signature:"b".repeat(64)},
  segments:[{requested:{start:time(0),end:time(12)},resolved:{start:time(0),end:time(11.9)},start_kind:"at_start",end_frames_moved:3,audio_source:null,audio_output:null,audio_packet_count:0,copied:null}],
};

async function setup(page: Page, options: {pending?:boolean; collapsed?:boolean; moved?:boolean; shortMoved?:boolean; files?:string[]; startupCut?:boolean; holdAnalysis?:boolean; holdExportPlan?:boolean; rejectExport?:boolean; scanning?:boolean; exact?:boolean; planOverride?:Partial<CutPlanPreview>; queueAfterEnqueue?:unknown; timeFormat?:string} = {}) {
  const fixture = healthyBackendFixture();
  fixture.startup.files = options.files ?? [source];
  fixture.responses.probeFile = {data:{duration:12,width:1920,height:1080,fps:30,has_audio:true,video_codec:"h264",audio_codec:"aac",file_size:15000000}};
  const analysis = {work_id:"scan",status:"ready",progress:1,coverage_end:time(12),keyframes:[time(0),time(4),time(8)],issue:null,
    analysis:{duration:time(12),frame_duration:{ticks:"1",time_base_num:1,time_base_den:30},exact_available:false,exact_reason:plan.exact_reason,issues:[],version:"1",streams:[]}};
  if (options.shortMoved) {
    fixture.responses.probeFile = {data:{duration:4+1/30,width:1920,height:1080,fps:30,has_audio:false}};
    analysis.analysis.duration = {ticks:"121",time_base_num:1,time_base_den:30};
  }
  fixture.responses.getCutAnalysis = options.pending ? {...analysis,status:"reading",analysis:null,progress:null}
    : options.scanning ? {...analysis,status:"reading",analysis:null,progress:0.5,coverage_end:time(6),keyframes:[time(0),time(4)]} : analysis;
  fixture.responses.analyzeCut = analysis;
  fixture.responses.enqueueWithOptions = {item_id:"cut-1"};
  fixture.responses.getSettings = {...fixture.responses.getSettings as object,profiles:[
    {profile_id:"compress",name:"Compress",workflow:"compression"},
    {profile_id:"up-one",name:"Upscale one",workflow:"upscale"},
    {profile_id:"up-two",name:"Upscale two",workflow:"upscale"},
  ]};
  if (options.holdAnalysis) fixture.holdMethods = ["getCutAnalysis"];
  if (options.rejectExport) fixture.responses.enqueueWithOptions = {ok:false,error:"The video changed. Check the cut points.",code:"SOURCE_CHANGED"};
  if (options.startupCut) fixture.responses.getSettings = {...fixture.responses.getSettings as object,last_task:"cut"};
  if (options.timeFormat) fixture.responses.getSettings = {...fixture.responses.getSettings as object,time_format:options.timeFormat};
  if (options.queueAfterEnqueue) fixture.queueStateAfterEnqueue = options.queueAfterEnqueue;
  await installFakeBackend(page,fixture);
  await page.addInitScript(({planJson,collapsed,moved,holdExportPlan,exact}) => {
    const plan = JSON.parse(planJson) as CutPlanPreview;
    const backend = window.tuckBackendClient!;
    const create = backend.createPlan.bind(backend);
    let cutPlans = 0;
    function createPlan(request: CutPlanRequest): Promise<BackendResult<CutPlanPayload>>;
    function createPlan(request: PlanRequest): Promise<BackendResult<DataPayload>>;
    async function createPlan(request: PlanRequest): Promise<BackendResult<DataPayload>> {
      const result = await create(request);
      if (request.operation !== "cut") return result;
      if (++cutPlans === 2 && holdExportPlan) {
        await new Promise<void>(resolve => {
          const release = window.__tuckReleaseHeld;
          window.__tuckReleaseHeld = (method,value) => method === "cut-plan" ? resolve() : release?.(method,value);
        });
      }
      const issues = collapsed ? [{code:"segment_collapsed",field:"segments",message:"A segment has no copyable frames."}] : [];
      if (exact) {
        const precise = request.precision === "exact";
        const tenth = (value: number) => ({ticks:String(value),time_base_num:1,time_base_den:10});
        return {ok:true,value:{data:{...plan,precision:precise ? "exact" : "keyframes",exact_available:true,exact_reason:"",issues,
          source_identity:{...plan.source_identity,path:String(request.source)},include_audio:request.include_audio === true,
          segments:plan.segments.map(segment => precise
            ? {...segment,resolved:{start:tenth(0),end:tenth(120)},start_kind:"exact",end_frames_moved:0,copied:{start:tenth(40),end:tenth(119)}}
            : segment)}}};
      }
      return {ok:true,value:{data:{...plan,source_identity:{...plan.source_identity,path:String(request.source)},include_audio:request.include_audio === true,issues,
        segments:collapsed ? plan.segments.map(segment => ({...segment,start_kind:"collapsed"}))
          : moved ? plan.segments.map(segment => ({...segment,start_kind:"moved",resolved:{...segment.resolved,start:{ticks:"40",time_base_num:1,time_base_den:10}}})) : plan.segments}}};
    }
    backend.createPlan = createPlan;
  },{planJson:JSON.stringify({...(options.shortMoved ? {...plan,exported_duration:{ticks:"1",time_base_num:1,time_base_den:30},segments:plan.segments.map(segment=>({...segment,requested:{start:time(0),end:analysis.analysis.duration},resolved:{start:time(4),end:analysis.analysis.duration},start_kind:"moved",end_frames_moved:0}))} : plan),...options.planOverride}),collapsed:options.collapsed,moved:options.moved,holdExportPlan:options.holdExportPlan,exact:options.exact});
  await page.goto("/");
  if (options.files?.length === 0) return;
  // timeline keyboard edits require decoded media metadata as well as probe data
  await page.locator("#vid").evaluate((video,duration) => {
    Object.defineProperty(video,"duration",{configurable:true,value:duration});
  },options.shortMoved ? 4+1/30 : 12);
  if (!options.startupCut) await expect(page.locator("#btn-one")).toBeEnabled();
}

test("lossless Inspector shows measured boundaries and exports only cut intent", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  // a clean start needs no note; the frames lost at the end stay in the tooltip
  const row = page.locator('#cut-list [data-cut-index="0"]');
  await expect(row.locator(".cut-status")).toBeHidden();
  await expect(row).toHaveAttribute("data-tip","Starts at the beginning · Ends 3 frames early");
  await expect(page.getByRole("radio",{name:/Exact/})).toBeDisabled();
  await expect(page.locator("#profile-card")).toBeHidden();
  await page.getByRole("button",{name:"Export cut",exact:true}).click();
  const request = await page.evaluate(() => window.__tuckFakeBackendCalls?.find(call => call.method === "enqueueWithOptions")?.args[0]);
  expect(request).toMatchObject({operation:"cut",source,plan_fingerprint:plan.fingerprint});
  expect(request).not.toHaveProperty("profile_id");
  expect(request).not.toHaveProperty("video_encoder");
});

test("a cut waiting or running in the queue shows its export instead of queuing it again", async ({page}) => {
  await setup(page,{queueAfterEnqueue:{items:[{id:"cut-1",source:"Morning ride.mp4",source_path:source,state:"running",progress:10}]}});
  await page.locator("#wf-l").click();
  await page.getByRole("button",{name:"Export cut",exact:true}).click();
  const polls = () => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "getQueueState").length ?? 0);
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.some(call => call.method === "enqueueWithOptions"))).toBe(true);
  const afterEnqueue = await polls();
  await expect.poll(polls).toBeGreaterThan(afterEnqueue + 1);
  // the queue reports "running"; the button leads to that export after every poll and opens it
  await expect(page.locator("#btn-one")).toHaveText("In Exports");
  await expect(page.locator("#btn-one")).toHaveAttribute("aria-label", "Exporting · 10%. Show in Exports");
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#btn-one").click();
  await expect(page.locator("#exports-panel")).toBeVisible();
  expect(await page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "enqueueWithOptions").length)).toBe(1);
});

test("checks Tuck cannot make and tracks it keeps are shown without blocking export", async ({page}) => {
  await setup(page,{planOverride:{
    container:"mkv",segments:[{...plan.segments[0]!,start_kind:"keyframe"}],output_path:"C:/videos/Morning ride_cut.mkv",chapter_count:2,
    unverified:[{code:"unverified_start",message:"Cut starts use keyframes that could not be confirmed as clean starting points.",field:null}],
    tracks:[
      {index:1,kind:"audio",codec:"aac",keep:true,reason:""},{index:2,kind:"audio",codec:"opus",keep:true,reason:""},
      {index:3,kind:"subtitle",codec:"ass",keep:true,reason:""},
      {index:4,kind:"data",codec:"bin_data",keep:false,reason:"Timecode and data tracks are not kept."},
    ],
  }});
  await page.locator("#wf-l").click();
  await expect(page.locator("#out-name")).toHaveText("Morning ride_cut.mkv");
  await expect(page.locator("#out-meta")).toContainText("MKV");
  await expect(page.locator("#out-tracks")).toHaveText("Also keeps 2 audio tracks, 1 subtitle track, 2 chapters");
  await expect(page.locator("#cut-dropped")).toHaveText("Timecode and data tracks are not kept.");
  await expect(page.locator("#cut-unchecked")).toContainText("Not checked");
  await expect(page.locator("#cut-unchecked")).toContainText("could not be confirmed");
  await expect(page.locator(".cut-status")).toHaveText("Starts on a keyframe · Ends 3 frames early · Start not checked");
  await expect(page.locator("#btn-one")).toBeEnabled();
});

test("a stale analysis response cannot replace the selected video's state", async ({page}) => {
  await setup(page,{files:[source,"C:/videos/Second.mp4"],holdAnalysis:true});
  await page.locator("#wf-l").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(1);
  await page.locator('[data-clip-path="C:/videos/Second.mp4"]').click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(2);
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis",{ok:false,error:"The old video is unavailable."}));
  await expect(page.locator("#cut-message")).not.toContainText("old video");
  await expect(page.locator("#btn-one")).toBeDisabled();
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis"));
  await expect(page.locator("#btn-one")).toBeEnabled();
});

test("selecting another video during export preparation prepares its Inspector", async ({page}) => {
  await setup(page,{files:[source,"C:/videos/Second.mp4"],holdAnalysis:true});
  await page.locator("#wf-l").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(1);
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis"));
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#btn-one").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(2);
  await page.locator('[data-clip-path="C:/videos/Second.mp4"]').click();
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis"));
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(3);
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis"));
  await expect(page.locator("#btn-one")).toBeEnabled();
});

test("changing tasks does not cancel a cut export already requested", async ({page}) => {
  await setup(page,{holdAnalysis:true});
  await page.locator("#wf-l").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(1);
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis"));
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#btn-one").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBe(2);
  await page.locator("#wf-c").click();
  await page.evaluate(() => window.__tuckReleaseHeld?.("getCutAnalysis"));
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "enqueueWithOptions").length)).toBe(1);
});

test("editing while export planning is pending discards the stale plan and prepares the edit", async ({page}) => {
  await setup(page,{holdExportPlan:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#btn-one").click();
  const plans = () => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "createPlan" && (call.args[0] as {operation?:string})?.operation === "cut").length);
  await expect.poll(plans).toBe(2);
  await page.locator("#tl-in").press("ArrowRight");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","0.01");
  await page.evaluate(() => window.__tuckReleaseHeld?.("cut-plan"));
  await expect.poll(plans).toBe(3);
  await expect(page.locator("#btn-one")).toBeEnabled();
  expect(await page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "enqueueWithOptions"))).toEqual([]);
});

test("changing cut options does not repeat the completed scan announcement", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#cut-announcement").evaluate(element => {
    element.setAttribute("data-updates","0");
    new MutationObserver(() => element.setAttribute("data-updates",String(Number(element.getAttribute("data-updates"))+1)))
      .observe(element,{childList:true,characterData:true,subtree:true});
  });
  await page.locator("#cut-audio").uncheck();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await expect(page.locator("#cut-announcement")).toHaveAttribute("data-updates","0");
});

test("export errors stay visible until the cut is retried", async ({page}) => {
  await setup(page,{rejectExport:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#btn-one").click();
  await expect(page.locator("#cut-message")).toHaveText("The video changed. Check the cut points.");
  await expect(page.locator("#cut-reread")).toBeVisible();
  await expect(page.locator("#btn-one")).toBeDisabled();
});

test("Read keyframes again reads the file again after a failed plan", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  // a plan the page turns away, as 0.8.0 did with every MP4
  await page.evaluate(() => {
    const backend = window.tuckBackendClient!;
    const create = backend.createPlan.bind(backend);
    (window as unknown as {__failPlans: boolean}).__failPlans = true;
    backend.createPlan = (async (request: {operation?: string}) =>
      request.operation === "cut" && (window as unknown as {__failPlans: boolean}).__failPlans
        ? {ok:false,error:{code:"invalid_result",message:"Desktop backend method createPlan returned an invalid result"}}
        : create(request as never)) as typeof backend.createPlan;
  });
  await page.locator("#cut-audio").uncheck();
  await expect(page.locator("#cut-message")).toHaveText("Desktop backend method createPlan returned an invalid result");
  const reads = () => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "analyzeCut").map(call => call.args));
  const before = (await reads())?.length ?? 0;
  await page.evaluate(() => { (window as unknown as {__failPlans: boolean}).__failPlans = false; });
  await page.locator("#cut-reread").click();
  await expect.poll(async () => (await reads())?.slice(before)).toEqual([[source, expect.any(String), false, true]]);
  await expect(page.locator("#cut-message")).toBeHidden();
  await expect(page.locator("#btn-one")).toBeEnabled();
});

test("export all uses the reviewed cut settings for each video", async ({page}) => {
  const files = [source,"C:/videos/Second.mp4","C:/videos/Third.mp4"];
  await setup(page,{files});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#cut-audio").uncheck();
  await expect(page.locator("#btn-one")).toBeEnabled();
  for (const path of files.slice(1)) {
    await page.locator(`[data-clip-path="${path}"]`).click();
    await expect(page.locator("#btn-one")).toBeEnabled();
  }
  await page.locator("#export-go summary").click();
  await page.getByRole("button",{name:"Export all cuts (3)",exact:true}).click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "enqueueWithOptions").length)).toBe(3);
  const requests = await page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "enqueueWithOptions").map(call=>call.args[0]));
  expect(requests).toEqual(files.map((source,index)=>expect.objectContaining({operation:"cut",source,include_audio:index !== 0,plan_fingerprint:plan.fingerprint})));
});

test("task switching keeps encoding settings, segments and per-video audio choices", async ({page}) => {
  await setup(page,{files:[source,"C:/videos/Second.mp4"]});
  await page.locator("#sz-badge").fill("42");
  await page.locator("#sz-badge").press("Enter");
  await page.locator("#tl-in").press("ArrowRight");
  const start = await page.locator("#tl-in").getAttribute("aria-valuenow");
  expect(start).toBe("0.01");
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#cut-audio").uncheck();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator('[data-clip-path="C:/videos/Second.mp4"]').click();
  await expect(page.locator("#cut-audio")).toBeChecked();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator('[data-clip-path="C:/videos/Morning ride.mp4"]').click();
  await expect(page.locator("#cut-audio")).not.toBeChecked();
  await page.locator("#wf-c").click();
  await expect(page.locator("#sz-badge")).toHaveValue("42");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow",start!);
});

test("entering Upscale from Lossless cut restores the last Upscale profile", async ({page}) => {
  await setup(page);
  await page.locator("#wf-u").click();
  await page.locator("#prof-pick").click();
  await page.locator('#prof-options [data-profile-id="up-two"]').click();
  await page.locator("#wf-c").click();
  await page.locator("#wf-l").click();
  await page.locator("#wf-u").click();
  await expect(page.locator("#prof-sel")).toHaveValue("up-two");
});

test("re-encoding edits and audio mutes stay on the clip and out of the cut", async ({page}) => {
  await setup(page);
  await page.locator("#insp-tab-edit").click();
  await page.getByRole("button",{name:"90° right",exact:true}).click();
  await page.locator("#source-audio-label").click();
  await page.locator("#insp-tab-export").click();
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  // the cut's own switch decides the audio; the audio timeline's mute does not apply here
  await expect(page.locator("#cut-audio")).toBeChecked();
  await expect(page.locator("#cut-audio")).toBeEnabled();
  await expect(page.locator("#source-audio-label")).toBeDisabled();
  await expect(page.locator("#source-audio-label")).toHaveAttribute("aria-pressed","false");
  const segment = page.locator('.tl-segment[data-segment-index="0"]');
  await segment.click();
  await page.keyboard.press("Shift+M");
  await expect(segment).not.toHaveAttribute("aria-label",/muted/);
  await page.locator("#btn-one").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.some(call => call.method === "enqueueWithOptions"))).toBe(true);
  const requests = await page.evaluate(() => window.__tuckFakeBackendCalls
    ?.filter(call => ["createPlan","enqueueWithOptions"].includes(call.method))
    .map(call => call.args[0] as {operation?: string})
    .filter(request => request.operation === "cut") ?? []);
  expect(requests.length).toBeGreaterThan(0);
  for (const request of requests) {
    expect(Object.keys(request).sort()).toEqual(expect.arrayContaining(["include_audio","operation","precision","segments","source"]));
    expect(request).not.toHaveProperty("edits");
    expect(request).not.toHaveProperty("without_edits");
    expect(request).toHaveProperty("include_audio",true);
  }
  await page.locator("#wf-c").click();
  await expect(page.locator("#source-audio-label")).toHaveAttribute("aria-pressed","true");
  await expect(segment).not.toHaveAttribute("aria-label",/muted/);
  await page.locator("#insp-tab-edit").click();
  await expect(page.locator('[data-action-click="transform-rotation"][data-rotation="90"]')).toHaveClass(/on/);
});

test("pending and too-short cuts cannot export", async ({page}) => {
  await setup(page,{pending:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toHaveText("Reading keyframes…");
  await expect(page.locator("#btn-one")).toBeDisabled();
  await expect(page.locator("#cut-list")).toContainText("Checking keyframes…");
  await expect(page.locator("#cut-scan-bar")).not.toHaveAttribute("value");
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "getCutAnalysis").length)).toBeGreaterThan(0);
  await page.locator("#wf-c").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call=>call.method === "cancelCutWork").length)).toBeGreaterThan(0);
});

test("a collapsed segment blocks export and empty selection stays useful", async ({page}) => {
  await setup(page,{collapsed:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#cut-list")).toContainText("Too short: no keyframe inside");
  await expect(page.locator("#btn-one")).toBeDisabled();
});

test("saved Lossless cut task opens without a video", async ({page}) => {
  await setup(page,{files:[],startupCut:true});
  await expect(page.locator("#wf-l")).toHaveAttribute("aria-pressed","true");
  await expect(page.locator("#cut-message")).toHaveText("Choose a video to cut.");
  await expect(page.locator("#btn-one")).toBeDisabled();
});

test("moving a one-frame cut preserves the timeline when it would be too short", async ({page}) => {
  const errors: string[] = [];
  page.on("pageerror",error => errors.push(error.message));
  await setup(page,{shortMoved:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.locator("#snap-all").click();
  await expect(page.locator("#toast-ct")).toContainText("too short for the timeline");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","0");
  await expect(page.locator("#btn-one")).toBeEnabled();
  expect(errors).toEqual([]);
});

for (const width of [1440,960]) {
  test(`Inspector keeps the timeline usable at ${width}`, async ({page}) => {
    await page.setViewportSize({width,height:width === 960 ? 640 : 900});
    await page.emulateMedia({reducedMotion:"reduce"});
    await setup(page,{moved:true});
    if (width === 960) await page.getByRole("button",{name:"Inspector",exact:true}).click();
    await page.locator("#wf-l").click();
    // a lossless cut folds the audio tools away; measure the toolbar once they're gone
    await expect(page.locator("#timeline-audio-tools")).toBeHidden();
    await expect(page.locator("#snap-all")).toBeVisible();
    await expect(page.locator(".edge-chip")).toBeVisible();
    await expect(page.locator("#btn-one")).toBeEnabled();
    const layout = await page.evaluate(() => {
      const rect = (id: string) => document.getElementById(id)!.getBoundingClientRect();
      return {inspector:rect("right").bottom,timeline:rect("audio-editor").top,footer:rect("export-go").bottom,main:rect("main").bottom,view:window.innerHeight,
        lane:rect("kf-lane").top,frame:rect("sequence-frame").top,toolbar:document.getElementById("timeline-row")!.scrollWidth-rect("timeline-row").width,chip:document.querySelector(".edge-chip")!.getBoundingClientRect().left,track:rect("tl-track").left};
    });
    expect(layout.inspector).toBeLessThanOrEqual(layout.timeline);
    expect(layout.lane).toBeGreaterThanOrEqual(layout.frame);
    expect(layout.chip).toBeGreaterThanOrEqual(layout.track);
    expect(layout.toolbar).toBeLessThanOrEqual(1);
    // the export button sits in the bottom bar and stays inside the window
    expect(layout.footer).toBeLessThanOrEqual(layout.view);
    await page.locator("#cut-list button").press("Enter");
    await expect(page.locator("#cut-list button")).toBeFocused();
    await page.locator("#snap-all").click();
    await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
    await expect(page.locator("#btn-one")).toBeEnabled();
    await page.locator("#btn-undo").click();
    await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","0");
    await expect(page.locator("#btn-one")).toBeEnabled();
    await page.locator("#btn-redo").click();
    await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
    await expect(page.locator("#btn-one")).toBeEnabled();
  });
}

test("keyframes show on the timeline only in the Lossless cut task", async ({page}) => {
  await setup(page);
  await expect(page.locator("#kf-lane")).toBeHidden();
  await expect(page.locator("#btn-kf-toggle")).toBeHidden();
  await expect(page.locator("#ptime")).toHaveText("0:00 / 0:12");
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await expect(page.locator("#kf-lane")).toBeVisible();
  await expect(page.locator("#kf-lane .kf")).toHaveCount(3);
  await expect(page.locator("#kf-lane .kf-unread")).toHaveCount(0);
  await expect(page.locator("#ptime")).toHaveText("0:00.00 / 0:12.00");
  await expect(page.locator("#btn-snap-toggle")).toHaveAttribute("data-tip","Snap to keyframes, playhead and clip edges");
  const toggle = page.getByRole("button",{name:"Show keyframes"});
  await expect(toggle).toHaveAttribute("aria-pressed","true");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed","false");
  await expect(page.locator("#kf-lane")).toBeHidden();
  await toggle.click();
  await expect(page.locator("#kf-lane")).toBeVisible();
  await page.locator("#wf-c").click();
  await expect(page.locator("#kf-lane")).toBeHidden();
  await expect(page.locator("#btn-kf-toggle")).toBeHidden();
  await expect(page.locator("#ptime")).toHaveText("0:00 / 0:12");
});

test("unread time during a scan is marked instead of looking empty", async ({page}) => {
  await setup(page,{scanning:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#kf-lane .kf")).toHaveCount(2);
  await expect(page.locator("#kf-lane .kf-scan")).toHaveAttribute("style",/width: 50%/);
  await expect(page.locator("#kf-lane .kf-unread")).toHaveAttribute("style",/left: 50%/);
  await expect(page.locator("#btn-one")).toHaveText("Reading keyframes…");
});

test("[ and ] move the playhead, or a focused handle, between keyframes", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await page.keyboard.press("]");
  await expect(page.locator("#ptime")).toHaveText("0:04.00 / 0:12.00");
  await page.keyboard.press("]");
  await expect(page.locator("#ptime")).toHaveText("0:08.00 / 0:12.00");
  await page.keyboard.press("[");
  await expect(page.locator("#ptime")).toHaveText("0:04.00 / 0:12.00");
  await page.locator("#tl-in").focus();
  await page.keyboard.press("]");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
  await expect(page.locator("#tl-in")).toBeFocused();
  await page.locator("#tl-out").focus();
  await page.keyboard.press("[");
  await expect(page.locator("#tl-out")).toHaveAttribute("aria-valuenow","8");
  await expect(page.locator("#ptime")).toHaveText("0:08.00 / 0:12.00");
  await page.locator("#btn-undo").click();
  await expect(page.locator("#tl-out")).toHaveAttribute("aria-valuenow","12");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
  await page.locator("#wf-c").click();
  await page.locator("#tl-in").focus();
  await page.keyboard.press("[");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
});

test("a start that moves shows its sliver and note, and the chip opens its cut", async ({page}) => {
  await setup(page,{moved:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  const chip = page.locator(".edge-chip");
  // the clip is wide enough to say it in its own time line, so the chip only shows when focused
  await expect(page.locator(".tl-segment .tl-cut-note")).toHaveText("starts 4.0 s later");
  await expect(chip).toHaveClass(/in-clip/);
  await expect(chip).toHaveCSS("opacity","0");
  await expect(chip).toHaveText("starts 4.0 s later");
  await expect(chip).toHaveAccessibleName("Segment 1. Starts at 0:04.000, the next keyframe, 4.0 s later than where you cut");
  await expect(page.locator(".tl-sliver")).toHaveCount(1);
  await expect(page.locator(".tl-segment.has-sliver")).toHaveCount(1);
  // the chip is a button, so it stays out of the timeline slider and keeps focus through repaints
  await expect(page.locator("#timeline .edge-chip")).toHaveCount(0);
  await chip.focus();
  await page.evaluate(() => { document.getElementById("btn-kf-toggle")!.click(); document.getElementById("btn-kf-toggle")!.click(); });
  await expect(chip).toBeFocused();
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuetext","0:00.000, exported from 0:04.000");
  await expect(page.locator("#tl-out")).toHaveAttribute("aria-valuetext","0:12.000, exported to 0:11.900");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Shift+Tab");
  await expect(chip).toBeFocused();
  await expect(chip).toHaveCSS("opacity","1");
  await page.keyboard.press("Enter");
  await expect(page.locator('#cut-list [data-cut-index="0"]')).toBeFocused();
  await expect(page.locator("#ptime")).toHaveText("0:04.00 / 0:12.00");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","0");
  await page.locator("#snap-all").click();
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
  await expect(page.locator(".edge-chip")).toHaveCount(0);
  await page.locator("#wf-c").click();
  await expect(page.locator(".tl-sliver")).toHaveCount(0);
  await expect(page.locator("#tl-in")).not.toHaveAttribute("aria-valuetext",/./);
});

test("the player bar marks the selected segment and steps between keyframes", async ({page}) => {
  await setup(page);
  const setStart = page.getByRole("button", {name: "Set start at the playhead"});
  await expect(setStart).toBeHidden();
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await expect(page.locator("#btn-cut-go-start .cut-point-value")).toHaveText("0:00.00");
  await expect(page.locator("#btn-cut-go-end .cut-point-value")).toHaveText("0:12.00");
  await page.getByRole("button", {name: "Next keyframe"}).click();
  await expect(page.locator("#ptime")).toHaveText("0:04.00 / 0:12.00");
  // on a keyframe only that one is lit
  await expect(page.locator("#kf-guides .kf-guide")).toHaveCount(1);
  await setStart.click();
  await expect(page.locator("#btn-cut-go-start .cut-point-value")).toHaveText("0:04.00");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
  // the Inspector reads cut points as precisely as the player bar
  await expect(page.locator("#cut-list .cut-range")).toHaveText("0:04.00 – 0:12.00");
  await page.getByRole("button", {name: "Go to the end"}).click();
  await expect(page.locator("#ptime")).toHaveText("0:11.97 / 0:12.00");
  await page.keyboard.press("Control+z");
  await expect(page.locator("#btn-cut-go-start .cut-point-value")).toHaveText("0:00.00");
  await page.locator("#wf-c").click();
  await expect(setStart).toBeHidden();
  // outside the cut task the toolbar has no summary; the time is in the corner over the tracks
  await expect(page.locator("#tl-time")).toBeHidden();
  await expect(page.locator("#tl-corner-time")).toHaveText(/^0:\d\d\.\d\d$/);
  await expect(page.locator("#tl-corner-time")).toHaveAttribute("aria-label", /^Playhead at 0:\d\d\.\d\d of 0:12\.00$/);
  await expect(page.getByRole("button", {name: "Next keyframe"})).toBeHidden();
  await expect(page.getByRole("button", {name: "Next frame"})).toBeVisible();
});

test("the player bar's buttons never run into the cut chips", async ({page}) => {
  // the longest time readout
  await setup(page,{timeFormat:"timecode"});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-cut-go-end .cut-point-value")).toHaveText("00:00:12:00");
  // across the three-column layout, where the player is narrowest
  for (const width of [1180, 1240, 1300, 1360, 1420, 1500]) {
    await page.setViewportSize({width,height:800});
    await page.waitForTimeout(100);
    const boxes = await page.locator("#stage-controls").evaluate(bar => [...bar.querySelectorAll<HTMLElement>("#ptime, button, input, .cut-point")]
      .filter(element => !element.closest(".cut-point") || element.classList.contains("cut-point"))
      .map(element => ({id: element.id || element.className, box: element.getBoundingClientRect(), shown: element.checkVisibility()}))
      .filter(item => item.shown && item.box.width > 0)
      .map(item => ({id: item.id, left: item.box.left, right: item.box.right})));
    for (const [index, a] of boxes.entries()) {
      for (const b of boxes.slice(index + 1)) {
        expect(a.right <= b.left + 0.5 || b.right <= a.left + 0.5, `${width}: ${a.id} overlaps ${b.id}`).toBe(true);
      }
    }
  }
});

test("a placed lossless row seeks its retained source at the matching project position", async ({page}) => {
  await setup(page);
  await page.locator("#btn-snap-toggle").click();
  const track = (await page.locator("#tl-track").boundingBox())!;
  const edge = (await page.locator(".tl-segment .clip-edge.start").boundingBox())!;
  const shift = track.width / 6;
  const y = edge.y + edge.height / 2;
  await page.mouse.move(edge.x + edge.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(edge.x + edge.width / 2 + shift, y, {steps:5});
  await page.mouse.up();
  const clip = (await page.locator(".tl-segment").boundingBox())!;
  await page.mouse.move(clip.x + 100, y);
  await page.mouse.down();
  await page.mouse.move(clip.x + 100 - shift, y, {steps:5});
  await page.mouse.up();
  await page.locator("#wf-l").click();
  const row = page.locator('#cut-list [data-cut-index="0"]');
  await expect(row).toBeVisible();
  await row.click();
  await expect(page.locator("#tl-corner-time")).toHaveText("0:00.00");
});

test("I past the end of a segment starts a new segment at the playhead", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  const next = page.getByRole("button", {name: "Next keyframe"});
  await next.click();
  await page.getByRole("button", {name: "Set end at the playhead"}).click();
  await expect(page.locator("#btn-cut-go-end .cut-point-value")).toHaveText("0:04.00");
  await next.click();
  await expect(page.locator("#ptime")).toHaveText("0:08.00 / 0:12.00");
  await page.keyboard.press("i");
  await expect(page.locator(".tl-segment")).toHaveCount(2);
  await expect(page.locator("#btn-cut-go-start .cut-point-value")).toHaveText("0:08.00");
  await expect(page.locator("#btn-cut-go-end .cut-point-value")).toHaveText("0:12.00");
  // the corner has the time, so the toolbar says how much of the video is kept
  await expect(page.locator("#tl-time")).toHaveText("Keeping 0:08.00 of 0:12.00");
  await expect(page.locator("#tl-corner-time")).toHaveText("0:08.00");
  // the test video never finishes seeking, so redrawing must not pull the playhead back to it
  await expect(page.locator("#seq-playhead")).toHaveAttribute("style",/left: 66\.66\d*7%/);
});

test("a start that copies from a later keyframe is marked in the player bar", async ({page}) => {
  await setup(page,{moved:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#cut-point-start")).toHaveClass(/late/);
  await expect(page.locator("#btn-cut-go-start")).toHaveAttribute("aria-label",/Starts at 0:04\.000, the next keyframe/);
});

test("dragging a start snaps to keyframes and lights the keyframe it copies from", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  const track = (await page.locator("#tl-track").boundingBox())!;
  const edge = (await page.locator('.tl-segment[data-segment-index="0"] .clip-edge.start').boundingBox())!;
  const x = (seconds: number) => track.x + track.width * seconds / 12;
  const y = edge.y + edge.height / 2;
  // the edge keeps the spot it was grabbed by, so each move aims the edge, not the pointer
  const grab = edge.x + edge.width / 2 - x(0);
  await page.mouse.move(edge.x + edge.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(x(3.96) + grab, y, {steps:6});
  await expect(page.locator("#kf-lane")).toHaveClass(/dragging/);
  await expect(page.locator("#kf-guides .kf-guide.landing")).toHaveCount(1);
  await page.mouse.up();
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
  await expect(page.locator("#kf-lane")).not.toHaveClass(/dragging/);
  await expect(page.locator("#kf-guides .kf-guide.landing")).toHaveCount(0);
  await page.locator("#btn-snap-toggle").click();
  const moved = (await page.locator('.tl-segment[data-segment-index="0"] .clip-edge.start').boundingBox())!;
  const movedGrab = moved.x + moved.width / 2 - x(4);
  await page.mouse.move(moved.x + moved.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(x(7.95) + movedGrab, y, {steps:6});
  await page.mouse.up();
  await expect(page.locator("#tl-in")).not.toHaveAttribute("aria-valuenow","4");
  await expect(page.locator("#tl-in")).not.toHaveAttribute("aria-valuenow","8");
});

test("a dragged start says how much later the cut starts, at the keyframe it copies from", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  const track = (await page.locator("#tl-track").boundingBox())!;
  const edge = (await page.locator('.tl-segment[data-segment-index="0"] .clip-edge.start').boundingBox())!;
  const y = edge.y + edge.height / 2;
  // the edge keeps the spot it was grabbed by, so each move aims the edge, not the pointer
  const grab = edge.x + edge.width / 2 - track.x;
  await page.mouse.move(edge.x + edge.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(track.x + track.width * 5.5 / 12 + grab, y, {steps:6});
  const note = page.locator("#kf-guides .kf-guide.landing .kf-landing-note");
  await expect(note).toHaveText("starts 2.5 s later");
  const noteBox = (await note.boundingBox())!;
  expect(noteBox.x + noteBox.width / 2).toBeCloseTo(track.x + track.width * 8 / 12, -1);
  // the clip shows its own range, so the bubble above it would only cover the ruler
  await expect(page.locator(".tl-segment.active .tl-segment-time")).toBeHidden();
  // close to the keyframe the note moves out from under the playhead's time
  await page.mouse.move(track.x + track.width * 7.8 / 12 + grab, y, {steps:3});
  await expect(note).toHaveText("starts 0.2 s later");
  const time = (await page.locator("#seq-playhead-time").boundingBox())!;
  expect((await note.boundingBox())!.x).toBeGreaterThanOrEqual(time.x + time.width);
  await page.mouse.move(track.x + track.width * 3.97 / 12 + grab, y, {steps:3});
  await expect(note).toHaveCount(0);
  await page.mouse.up();
  await expect(page.locator(".kf-landing-note")).toHaveCount(0);
});

test("Exact is chosen by pointer or keyboard and shows what is re-encoded", async ({page}) => {
  await setup(page,{exact:true});
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  const exact = page.getByRole("radio",{name:/Exact/});
  const keyframes = page.getByRole("radio",{name:"On keyframes"});
  await expect(exact).toBeEnabled();
  await expect(keyframes).toBeChecked();
  await expect(page.locator("#cut-exact-note")).toHaveText("Cuts on any frame. Re-encodes only from each cut to its nearest keyframe.");
  await keyframes.focus();
  await page.keyboard.press("ArrowDown");
  await expect(exact).toBeChecked();
  await expect(exact).toBeFocused();
  await expect(page.locator("#cut-list .cut-status")).toHaveText("Exact · 4.1 s re-encoded");
  await expect(page.locator("#cut-list .cut-status")).toHaveClass(/exact/);
  await expect(page.locator(".tl-sliver.exact")).toHaveCount(1);
  await expect(page.locator(".edge-chip.exact")).toHaveText("4.0 s re-encoded");
  await expect(page.locator(".edge-chip.exact")).toHaveAccessibleName("Segment 1. Starts exactly at 0:00.000. 4.0 s near the start is re-encoded");
  await expect(page.locator("#snap-all")).toBeHidden();
  const plans = await page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "createPlan").map(call => (call.args[0] as {precision?:string}).precision));
  expect(plans?.at(-1)).toBe("exact");
  await page.locator("#btn-one").click();
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "enqueueWithOptions").length)).toBe(1);
  const request = await page.evaluate(() => window.__tuckFakeBackendCalls?.find(call => call.method === "enqueueWithOptions")?.args[0]);
  expect(request).toMatchObject({operation:"cut",precision:"exact"});
  await keyframes.click();
  await expect(keyframes).toBeChecked();
  await expect(page.locator(".tl-sliver.exact")).toHaveCount(0);
});

test("changing precision keeps the Inspector steady and does not read keyframes again", async ({page}) => {
  await setup(page,{exact:true,holdExportPlan:true});
  // a Compress preview plan may or may not land before the switch, so only cut plans are counted
  const cutPlans = () => page.evaluate(() => window.__tuckFakeBackendCalls
    ?.filter(call => call.method === "createPlan" && (call.args[0] as {operation?:string}).operation === "cut")
    .map(call => (call.args[0] as {precision?:string}).precision));
  await page.locator("#wf-l").click();
  await expect.poll(cutPlans).toEqual(["keyframes"]);
  await expect(page.locator("#cut-list .cut-status")).toHaveText("Starts at the beginning · Ends 3 frames early");
  await expect(page.locator("#btn-one")).toBeEnabled();
  const before = await page.locator("#insp-cut").boundingBox();
  await page.evaluate(() => {
    const button = document.getElementById("btn-one")!;
    new MutationObserver(() => { if (button.hasAttribute("disabled")) document.body.dataset.exportBlinked = "true"; })
      .observe(button,{attributes:true,attributeFilter:["disabled"]});
  });
  await page.getByRole("radio",{name:/Exact/}).click();
  await expect.poll(cutPlans).toEqual(["keyframes","exact"]);
  // the new plan is held; the last one stays on screen and the button stays usable
  await expect(page.locator("#btn-one")).toHaveText("Export cut");
  await expect(page.locator("#btn-one")).toBeEnabled();
  await expect(page.locator("#cut-scan")).toBeHidden();
  await expect(page.locator("#cut-list .cut-status")).toHaveText("Starts at the beginning · Ends 3 frames early");
  await expect(page.locator("#out-name")).toHaveText("Morning ride_cut.mp4");
  expect((await page.locator("#insp-cut").boundingBox())?.height).toBe(before?.height);
  expect(await page.evaluate(() => document.body.dataset.exportBlinked)).toBeUndefined();
  expect(await cutPlans()).toEqual(["keyframes","exact"]);
  // an export clicked now waits for the new plan and sends that one
  await page.locator("#btn-one").click();
  await page.evaluate(() => window.__tuckReleaseHeld?.("cut-plan"));
  await expect(page.locator("#cut-list .cut-status")).toHaveText("Exact · 4.1 s re-encoded");
  await expect.poll(() => page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "enqueueWithOptions").length)).toBe(1);
  const request = await page.evaluate(() => window.__tuckFakeBackendCalls?.find(call => call.method === "enqueueWithOptions")?.args[0]);
  expect(request).toMatchObject({operation:"cut",precision:"exact"});
  expect(await page.evaluate(() => window.__tuckFakeBackendCalls?.filter(call => call.method === "analyzeCut").length)).toBe(0);
});

test("Exact stays disabled with the reason when this video cannot use it", async ({page}) => {
  await setup(page);
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await expect(page.getByRole("radio",{name:/Exact/})).toBeDisabled();
  await expect(page.getByRole("radio",{name:"On keyframes"})).toBeChecked();
  await expect(page.locator("#cut-exact-note")).toHaveText("Exact cutting is not available yet.");
});

for (const width of [1440,960]) {
  test(`Exact fits the Inspector and timeline at ${width}`, async ({page}) => {
    await page.setViewportSize({width,height:width === 960 ? 640 : 900});
    await setup(page,{exact:true});
    if (width === 960) await page.getByRole("button",{name:"Inspector",exact:true}).click();
    await page.locator("#wf-l").click();
    await page.getByRole("radio",{name:/Exact/}).click();
    await expect(page.locator(".edge-chip.exact")).toBeVisible();
    await expect(page.locator("#btn-one")).toBeEnabled();
    const layout = await page.evaluate(() => {
      const rect = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
      return {inspector:rect("#right").bottom,timeline:rect("#audio-editor").top,row:rect("#cut-list .cut-status"),panel:rect("#insp-cut")};
    });
    expect(layout.inspector).toBeLessThanOrEqual(layout.timeline);
    expect(layout.row.right).toBeLessThanOrEqual(layout.panel.right + 1);
  });
}

test("at 960 the cut Inspector leaves the timeline usable by keyboard", async ({page}) => {
  await page.setViewportSize({width:960,height:640});
  await setup(page);
  await page.getByRole("button",{name:"Inspector",exact:true}).click();
  await page.locator("#wf-l").click();
  await expect(page.locator("#btn-one")).toBeEnabled();
  await expect(page.locator("#audio-editor")).not.toHaveAttribute("inert",/.*/);
  await expect(page.locator("#right")).toHaveAttribute("aria-modal","false");
  await page.locator("#tl-in").focus();
  await expect(page.locator("#tl-in")).toBeFocused();
  await page.keyboard.press("]");
  await expect(page.locator("#tl-in")).toHaveAttribute("aria-valuenow","4");
  // a lossless cut folds the audio tools away; trimming shows Reset and the toolbar still fits
  await expect(page.getByRole("button",{name:"Add audio"})).toBeHidden();
  expect(await page.evaluate(() => { const row = document.getElementById("timeline-row")!; return row.scrollWidth - row.clientWidth; })).toBeLessThanOrEqual(1);
  // the Inspector stops above the player bar, which stays usable
  const inspector = (await page.locator("#right").boundingBox())!;
  const bar = (await page.locator("#player-bar").boundingBox())!;
  expect(inspector.y + inspector.height).toBeLessThanOrEqual(bar.y + 1);
  await expect(page.locator("#stage")).toHaveAttribute("inert",/.*/);
  await page.getByRole("button",{name:"Next keyframe"}).click();
  await expect(page.locator("#ptime")).toHaveText("0:08.00 / 0:12.00");
  // other tasks keep the modal drawer
  await page.locator("#wf-c").click();
  await expect(page.locator("#center")).toHaveAttribute("inert",/.*/);
  await expect(page.locator("#audio-editor")).toHaveAttribute("inert",/.*/);
  await expect(page.locator("#right")).toHaveAttribute("aria-modal","true");
});

test("stepping through an hour of keyframes restyles only what changed", async ({page}) => {
  const hour = 3600;
  const second = (seconds: number) => ({ticks:String(seconds*60),time_base_num:1,time_base_den:60});
  const fixture = healthyBackendFixture();
  fixture.startup.files = [source];
  fixture.responses.probeFile = {data:{duration:hour,width:1920,height:1080,fps:60,has_audio:true,video_codec:"hevc",audio_codec:"aac",file_size:17e9}};
  const keyframes = Array.from({length:hour},(_,index) => second(index));
  const analysis = {work_id:"scan",status:"ready",progress:1,coverage_end:second(hour),keyframes,keyframe_count:hour,keyframes_from:0,keyframes_revision:1,issue:null,
    analysis:{duration:second(hour),frame_duration:{ticks:"1",time_base_num:1,time_base_den:60},exact_available:false,exact_reason:"",issues:[],version:"1",streams:[]}};
  fixture.responses.getCutAnalysis = analysis;
  fixture.responses.analyzeCut = analysis;
  await installFakeBackend(page,fixture);
  await page.goto("/");
  await page.locator("#vid").evaluate((video,duration) => { Object.defineProperty(video,"duration",{configurable:true,value:duration}); },hour);
  await page.locator("#wf-l").click();
  await expect(page.locator("#kf-lane .kf")).toHaveCount(hour);
  await page.keyboard.press("]");
  await expect(page.locator("#ptime")).toHaveText("0:01.00 / 1:00:00.00");
  // Chromium's trace says how many elements each style update touched; a :has() above the
  // keyframe lane once made every step restyle all of them, which made holding ] slow
  const cdp = await page.context().newCDPSession(page);
  const restyled: number[] = [];
  cdp.on("Tracing.dataCollected",({value}) => {
    for (const event of value) {
      const args: unknown = event.args;
      if (event.name === "UpdateLayoutTree" && typeof args === "object" && args && "elementCount" in args && typeof args.elementCount === "number") restyled.push(args.elementCount);
    }
  });
  const complete = new Promise(resolve => cdp.once("Tracing.tracingComplete",resolve));
  await cdp.send("Tracing.start",{categories:"devtools.timeline",transferMode:"ReportEvents"});
  await page.keyboard.press("]");
  await expect(page.locator("#ptime")).toHaveText("0:02.00 / 1:00:00.00");
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await cdp.send("Tracing.end");
  await complete;
  expect(restyled.length).toBeGreaterThan(0);
  expect(Math.max(...restyled)).toBeLessThan(500);
});
