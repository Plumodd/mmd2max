/* Isolated deformation test. Never fileIn in an artist's session.
   3dsmaxbatch.exe <this.ms> -sceneFile <scene.max> -safescene on
   Set MMD2MAX_POSE_OUT to a new empty directory before launch.
   The alternative 3dsmax.exe -U MAXScript mode also requires
   MMD2MAX_POSE_ALLOW_UI=1 and MMD2MAX_POSE_SCENE=<absolute scene.max>.
   Run py -3 tools/probe_skin_pose.py <output directory> afterwards.
   Optional MMD2MAX_POSE_FINGERS=1 adds MCP flexion on a five-finger rig.
   No scene on disk is ever saved or overwritten. */
(
    fn probeVec stream p =
    (
        writeFloat stream p.x
        writeFloat stream p.y
        writeFloat stream p.z
    )

    fn probeNode label =
    (
        local obj = getNodeByName label exact:true
        if obj == undefined do throw ("Missing Biped node: " + label)
        obj
    )

    fn probeMesh =
    (
        local meshes = #()
        for obj in geometry do
        (
            for md in obj.modifiers where (classOf md) == Skin do append meshes obj
        )
        if meshes.count != 1 do throw ("Expected one Skin mesh, found " + (meshes.count as string))
        meshes[1]
    )

    fn probeRodrigues v ax c s =
    (
        v * c + (cross ax v) * s + ax * ((dot ax v) * (1.0 - c))
    )

    fn probeJoint proximal hinge distal =
    (
        local tm = hinge.transform
        local parentTM = proximal.transform
        #(proximal.transform.translationpart, tm.translationpart, distal.transform.translationpart, \
          (normalize tm.row1), (normalize tm.row2), (normalize tm.row3), \
          (normalize parentTM.row1), (normalize parentTM.row2), (normalize parentTM.row3))
    )

    fn probeCapture obj path includeFaces =
    (
        local meshCopy = snapshotAsMesh obj
        local objectTM = obj.objectTransform
        local stream = fopen path "wb"
        if stream == undefined do throw ("Cannot write " + path)
        local err = undefined
        try
        (
            writeLong stream meshCopy.numVerts
            writeLong stream meshCopy.numFaces
            for vi = 1 to meshCopy.numVerts do probeVec stream ((getVert meshCopy vi) * objectTM)
            if includeFaces do
            (
                for fi = 1 to meshCopy.numFaces do
                (
                    local faceIds = getFace meshCopy fi
                    writeLong stream ((faceIds.x as integer) - 1)
                    writeLong stream ((faceIds.y as integer) - 1)
                    writeLong stream ((faceIds.z as integer) - 1)
                    writeLong stream (getFaceMatID meshCopy fi)
                )
            )
        )
        catch (err = getCurrentException())
        fclose stream
        if err != undefined do throw err
    )

    fn probePose outRoot sideTag probeType deg link1 link2 link3 report =
    (
        local sample = sideTag + "_" + probeType + "_" + (deg as string)
        format "begin %\n" sample to:report
        flush report
        local prefix = "Bip001 " + sideTag + " "
        local proximal = probeNode (prefix + link1)
        local hinge = probeNode (prefix + link2)
        local distal = probeNode (prefix + link3)
        local obj = probeMesh()
        local before = probeJoint proximal hinge distal
        local originalQ = hinge.transform.rotation
        local limb = normalize (before[3] - before[2])
        local wanted = [0,-1,0]
        if probeType == "knee" do wanted = [0,1,0]
        if probeType == "wrist" do wanted = [0,0,-1]
        local ax = cross limb wanted
        -- Flex toward the palm, independently of which side is under test.
        if matchPattern probeType pattern:"mcp?" do
        (
            local indexJoint = probeNode (prefix + "Finger11")
            local pinkyJoint = probeNode (prefix + "Finger41")
            local thumbJoint = probeNode (prefix + "Finger0")
            local rowDir = pinkyJoint.transform.translationpart - indexJoint.transform.translationpart
            local palmDir = cross rowDir limb
            local towardThumb = thumbJoint.transform.translationpart - before[2]
            if (dot palmDir towardThumb) < 0 do palmDir = -palmDir
            ax = cross limb palmDir
        )
        -- Use the actual hinge line: a world-space sagittal target can force
        -- Biped to move the entire thigh to compensate for an oblique knee.
        if probeType == "knee" or probeType == "elbow" do
        (
            local nativeAxis = before[6]
            if (dot nativeAxis ax) < 0 do nativeAxis = -nativeAxis
            ax = nativeAxis
        )
        -- Roll the hand about elbow->wrist. Rotating the forearm itself
        -- would spin the entire skin including the upper-arm sleeve.
        if probeType == "hand_roll" do ax = before[2] - before[1]
        if (length ax) < 0.001 do throw ("Degenerate test axis: " + sample)
        ax = normalize ax
        local c = cos deg
        local s = sin deg
        local u = probeRodrigues before[4] ax c s
        local v = probeRodrigues before[5] ax c s
        local w = probeRodrigues before[6] ax c s
        local targetTM = matrix3 u v w [0,0,0]
        local bent = undefined
        local err = undefined
        try
        (
            -- Animation mode, no Figure calibration or mesh edits.
            biped.setTransform hinge #rotation targetTM.rotation true
            probeCapture obj (outRoot + sample + ".bin") false
            bent = probeJoint proximal hinge distal
        )
        catch (err = getCurrentException())
        biped.setTransform hinge #rotation originalQ true
        if err != undefined do throw err
        local restored = probeJoint proximal hinge distal
        local data = fopen (outRoot + sample + ".joint") "wb"
        if data == undefined do throw ("Cannot record joint: " + sample)
        probeVec data ax
        for states in #(before, bent, restored) do
            for pt in states do probeVec data pt
        fclose data
        local drift = 0.0
        for k = 1 to before.count do
        (
            local gap = distance before[k] restored[k]
            if gap > drift do drift = gap
        )
        format "end % pivot_delta=% tip_delta=% restore_error=%\n" sample \
            (distance bent[2] before[2]) (distance bent[3] before[3]) drift to:report
        flush report
        drift
    )

    fn probeLoad path =
    (
        if not (doesFileExist path) do throw ("Missing scene: " + path)
        if not (loadMaxFile path quiet:true) do throw ("Cannot load scene: " + path)
    )

    fn probeRun outRoot scenePath report =
    (
        local root = probeNode "Bip001"
        if root.controller.figureMode do throw "Biped still in Figure mode"
        format "version=2\nscene=%\n" scenePath to:report
        probeCapture (probeMesh()) (outRoot + "rest.bin") true
        local tests = #( \
            #("elbow", "UpperArm", "Forearm", "Hand", #(30,60)), \
            #("knee", "Thigh", "Calf", "Foot", #(30,60)), \
            #("hand_roll", "Forearm", "Hand", "Finger2", #(35,65)), \
            #("wrist", "Forearm", "Hand", "Finger2", #(20,40)) \
        )
        local envClass = dotNetClass "System.Environment"
        if (envClass.GetEnvironmentVariable "MMD2MAX_POSE_FINGERS") == "1" do
        (
            format "test_fingers=1\n" to:report
            for fingerNum = 1 to 4 do
            (
                local token = fingerNum as string
                append tests #("mcp" + token, "Hand", "Finger" + token, "Finger" + token + "1", #(60))
            )
        )
        for testItem in tests do
        (
            for sideTag in #("L","R") do
            (
                for deg in testItem[5] do
                (
                    local drift = probePose outRoot sideTag testItem[1] deg testItem[2] testItem[3] testItem[4] report
                    if drift > 0.001 do
                    (
                        format "reload after controller drift\n" to:report
                        probeLoad scenePath
                    )
                )
            )
        )
        probeCapture (probeMesh()) (outRoot + "restored.bin") false
        format "COMPLETE\n" to:report
    )

    local env = dotNetClass "System.Environment"
    local cmd = env.CommandLine
    local outRoot = env.GetEnvironmentVariable "MMD2MAX_POSE_OUT"
    local scenePath = env.GetEnvironmentVariable "MMD2MAX_POSE_SCENE"
    local uiPermit = env.GetEnvironmentVariable "MMD2MAX_POSE_ALLOW_UI"
    local batchRun = matchPattern cmd pattern:"* -batch *" ignoreCase:true
    local freshUI = (uiPermit == "1") and (maxFileName == "") and (objects.count == 0) \
        and (matchPattern cmd pattern:"* -U MAXScript *probe_skin_pose.ms*" ignoreCase:true)
    if not (batchRun or freshUI) do throw "Only use a dedicated 3dsmaxbatch or a new, explicitly enabled -U process"
    if outRoot == undefined or outRoot == "" do throw "Set MMD2MAX_POSE_OUT to an empty directory"
    outRoot = outRoot + "\\"
    if not (doesDirectoryExist outRoot) do throw "Create the output directory first"
    if (getFiles (outRoot + "*")).count != 0 do throw "Pose output directory must be empty"
    local report = createFile (outRoot + "probe.log") encoding:#utf8
    if report == undefined do throw "Cannot open probe.log"
    local err = undefined
    try
    (
        setSilentMode true
        if batchRun and maxFileName != "" then
            scenePath = maxFilePath + maxFileName
        else
        (
            if scenePath == undefined or scenePath == "" do throw "Missing MMD2MAX_POSE_SCENE"
            probeLoad scenePath
        )
        probeRun outRoot scenePath report
    )
    catch (err = getCurrentException())
    if err != undefined do format "ERROR: %\n" err to:report
    close report
    if freshUI do quitMax quiet:true
    if err != undefined do throw err
)
