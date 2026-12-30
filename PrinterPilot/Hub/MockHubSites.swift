import Foundation

/// The demo Mac's MakerWorld and Printables, for the simulator, previews and tests (`docs/HUB-API-CONTRACT.md`, "Model sites,
/// native"). It fetches nothing from either site.
///
/// EVERY ENTRY IS INVENTED: titles, ids, designers, descriptions and picture addresses are made up, in the shape each site
/// uses. The picture addresses lead nowhere, so the simulator draws grey placeholders. Licences are spread across the
/// kinds so each screen state can be seen.
extension MockHub {
    // (id, title, designer, avatar, likes, downloads, rating, thumb, full image)
    nonisolated static let printablesRows: [(String, String, String, String, Int, Int, Double, String, String)] = [
        ("247558", "Sample wallet 01 (print in place)", "designer_1", "https://media.printables.com/media/auth/avatars/example.png", 27714, 141887, 4.7, "https://media.printables.com/media/prints/247558/images/9501060_c2839aee-179d-1830-de27-8e41572444aa/thumbs/inside/640x480/jpg/picture_f2ffd7.webp", "https://media.printables.com/media/prints/247558/images/9501060_c2839aee-179d-1830-de27-8e41572444aa/picture_f2ffd7.jpg"),
        ("2138", "Sample collapsing katana 01 (print in place)", "designer_2", "https://media.printables.com/media/auth/avatars/example.png", 15685, 125874, 4.6, "https://media.printables.com/media/prints/2138/images/99161_b3d14b44-b764-fb0e-e797-29bff493392e/thumbs/inside/640x480/jpg/picture_e181b3.webp", "https://media.printables.com/media/prints/2138/images/99161_b3d14b44-b764-fb0e-e797-29bff493392e/picture_e181b3.png"),
        ("48931", "Sample clip 01 (print in place)", "designer_3", "https://media.printables.com/media/auth/avatars/example.png", 8372, 54270, 4.8, "https://media.printables.com/media/prints/48931/images/936960_ca1416db-8e65-30fa-0da0-4951f4a57cec/thumbs/inside/640x480/jpg/picture_525647.webp", "https://media.printables.com/media/prints/48931/images/936960_ca1416db-8e65-30fa-0da0-4951f4a57cec/picture_525647.jpg"),
        ("331341", "Sample collapsing katana 02 (print in place)", "designer_2", "https://media.printables.com/media/auth/avatars/example.png", 8608, 89570, 4.6, "https://media.printables.com/media/prints/331341/images/9597178_9e5a4a40-7c87-2d24-a40d-a5ac72234cea/thumbs/inside/640x480/jpg/picture_8f6f35.webp", "https://media.printables.com/media/prints/331341/images/9597178_9e5a4a40-7c87-2d24-a40d-a5ac72234cea/picture_8f6f35.png"),
        ("1326", "Sample collapsing lightsaber 01 (print in place)", "designer_2", "https://media.printables.com/media/auth/avatars/example.png", 10623, 56467, 4.9, "https://media.printables.com/media/prints/1326/images/99012_afd1005a-ba9d-05ab-25f7-3de442b496ef/thumbs/inside/640x480/jpg/picture_f6b144.webp", "https://media.printables.com/media/prints/1326/images/99012_afd1005a-ba9d-05ab-25f7-3de442b496ef/picture_f6b144.png"),
        ("314859", "Sample cat 02 (print in place)", "designer_4", "https://media.printables.com/media/auth/avatars/example.png", 7465, 57615, 5.0, "https://media.printables.com/media/prints/314859/images/9898593_e690d7a1-2513-3bf1-f743-65874fd43a22_86150226-bcb1-2156-3fd6-f5dab54a7712/thumbs/inside/640x480/jpg/picture_c35967.webp", "https://media.printables.com/media/prints/314859/images/9898593_e690d7a1-2513-3bf1-f743-65874fd43a22_86150226-bcb1-2156-3fd6-f5dab54a7712/picture_c35967.jpg"),
        ("790893", "Sample model 10 (print in place)", "designer_5", "https://media.printables.com/media/auth/avatars/example.png", 9988, 37828, 4.6, "https://media.printables.com/media/prints/790893/images/9144917_33057649-4e83-ccfe-d708-9e082d057b45/thumbs/inside/640x480/jpg/picture_923e1b.webp", "https://media.printables.com/media/prints/790893/images/9144917_33057649-4e83-ccfe-d708-9e082d057b45/picture_923e1b.png"),
        ("6712", "Sample stand 01 (print in place)", "designer_6", "https://media.printables.com/media/auth/avatars/example.png", 8226, 59303, 4.8, "https://media.printables.com/media/prints/6712/images/9365_b1e87bff-17dd-41b5-f60b-81f4a5221fee/thumbs/inside/640x480/jpg/picture_c05b1e.webp", "https://media.printables.com/media/prints/6712/images/9365_b1e87bff-17dd-41b5-f60b-81f4a5221fee/picture_c05b1e.jpg"),
        ("875993", "Sample fidget 02 (print in place)", "designer_7", "https://media.printables.com/media/auth/avatars/example.png", 12519, 124564, 4.2, "https://media.printables.com/media/prints/875993/images/9293842_5c6da22b-4b99-ab04-5960-26b942640c96_8f369283-e8fa-44b9-6f77-6b8f677e2a26/thumbs/inside/640x480/jpg/picture_a73da3.webp", "https://media.printables.com/media/prints/875993/images/9293842_5c6da22b-4b99-ab04-5960-26b942640c96_8f369283-e8fa-44b9-6f77-6b8f677e2a26/picture_a73da3.png"),
        ("105073", "Sample collapsing paddle 01 (print in place)", "designer_2", "https://media.printables.com/media/auth/avatars/example.png", 6188, 70355, 4.7, "https://media.printables.com/media/prints/105073/images/9430680_a8345c2b-3d4a-064e-f354-e7d4e51177b9/thumbs/inside/640x480/jpg/picture_4c7a64.webp", "https://media.printables.com/media/prints/105073/images/9430680_a8345c2b-3d4a-064e-f354-e7d4e51177b9/picture_4c7a64.png"),
        ("11049", "Sample clip 02 (print in place)", "designer_8", "https://media.printables.com/media/auth/avatars/example.png", 7652, 34464, 4.9, "https://media.printables.com/media/prints/11049/images/983375_efacfae7-b3a3-267d-54a4-640f54b2f1df/thumbs/inside/640x480/jpg/picture_46db78.webp", "https://media.printables.com/media/prints/11049/images/983375_efacfae7-b3a3-267d-54a4-640f54b2f1df/picture_46db78.jpg"),
        ("23238", "Sample jet 01 (print in place)", "designer_9", "https://media.printables.com/media/auth/avatars/example.png", 8903, 41865, 4.9, "https://media.printables.com/media/prints/23238/images/949479_b70f17c9-dbc3-461f-6623-7d8b8029a79d/thumbs/inside/640x480/jpg/picture_516034.webp", "https://media.printables.com/media/prints/23238/images/949479_b70f17c9-dbc3-461f-6623-7d8b8029a79d/picture_516034.jpg"),
        ("57342", "Sample lamp 01 (print in place)", "designer_10", "https://media.printables.com/media/auth/avatars/example.png", 6533, 22166, 4.9, "https://media.printables.com/media/prints/57342/images/912336_50a36e4d-9c77-f6d9-0291-2c91893f0ad2/thumbs/inside/640x480/jpg/picture_3fa405.webp", "https://media.printables.com/media/prints/57342/images/912336_50a36e4d-9c77-f6d9-0291-2c91893f0ad2/picture_3fa405.jpg"),
        ("436867", "Sample glider 01 (print in place)", "designer_11", "https://media.printables.com/media/auth/avatars/example.png", 8789, 51857, 4.6, "https://media.printables.com/media/prints/436867/images/9560206_a8281099-8d1d-ef34-1a2e-5ecd5808f911/thumbs/inside/640x480/jpg/picture_4f08ad.webp", "https://media.printables.com/media/prints/436867/images/9560206_a8281099-8d1d-ef34-1a2e-5ecd5808f911/picture_4f08ad.jpg"),
        ("100097", "Sample knife 01 (print in place)", "designer_12", "https://media.printables.com/media/auth/avatars/example.png", 4645, 60606, 4.8, "https://media.printables.com/media/prints/100097/images/9119616_4cb2de15-2fb5-97d9-2990-e6b51096bd58_29f36533-ecc3-8dda-89d1-a1b50dceac6e/thumbs/inside/640x480/jpg/3d-thumb-butterfly.webp", "https://media.printables.com/media/prints/100097/images/9119616_4cb2de15-2fb5-97d9-2990-e6b51096bd58_29f36533-ecc3-8dda-89d1-a1b50dceac6e/3d-thumb-butterfly.jpg"),
        ("836839", "Sample clamp 01 (print in place)", "designer_13", "https://media.printables.com/media/auth/avatars/example.png", 11699, 35506, 4.9, "https://media.printables.com/media/prints/836839/images/9109122_1cf1c1a2-de90-c197-cb79-9d403c7be15d_1857fb10-6223-b27b-33eb-e2cb818dbcea/thumbs/inside/640x480/jpg/picture_a7920d.webp", "https://media.printables.com/media/prints/836839/images/9109122_1cf1c1a2-de90-c197-cb79-9d403c7be15d_1857fb10-6223-b27b-33eb-e2cb818dbcea/picture_a7920d.jpg"),
        ("105501", "Sample cannon 01 (print in place)", "designer_14", "https://media.printables.com/media/auth/avatars/example.png", 7265, 31934, 4.9, "https://media.printables.com/media/prints/105501/images/9109743_2c2e4172-6ebd-1d8a-36a1-62aa45438b67/thumbs/inside/640x480/jpg/picture_9877b6.webp", "https://media.printables.com/media/prints/105501/images/9109743_2c2e4172-6ebd-1d8a-36a1-62aa45438b67/picture_9877b6.jpg"),
        ("102399", "Sample clip 04 (print in place)", "designer_15", "https://media.printables.com/media/auth/avatars/example.png", 9383, 24658, 4.4, "https://media.printables.com/media/prints/102399/images/9252539_6fd4ab74-c547-e587-ae47-1a9fd10f46c7/thumbs/inside/640x480/jpg/picture_e4179b.webp", "https://media.printables.com/media/prints/102399/images/9252539_6fd4ab74-c547-e587-ae47-1a9fd10f46c7/picture_e4179b.jpg"),
        ("1003010", "Sample fidget 01 (print in place)", "designer_16", "https://media.printables.com/media/auth/avatars/example.png", 3253, 24790, 4.9, "https://media.printables.com/media/prints/da3dbd88-d8e6-8edd-8c0b-33f1b9ffca78/images/9914677_7085de07-dfb7-e26e-305b-0adee72480f4_ae3fa8ee-ba1e-34e8-1354-cd0d41941f6f/thumbs/inside/640x480/jpg/picture_c5b8cc.webp", "https://media.printables.com/media/prints/da3dbd88-d8e6-8edd-8c0b-33f1b9ffca78/images/9914677_7085de07-dfb7-e26e-305b-0adee72480f4_ae3fa8ee-ba1e-34e8-1354-cd0d41941f6f/picture_c5b8cc.png"),
        ("323940", "Sample fidget 05 (print in place)", "designer_17", "https://media.printables.com/media/auth/avatars/example.png", 4929, 40839, 4.8, "https://media.printables.com/media/prints/323940/images/9477465_e692dd35-eb27-2473-2759-a0d2b2f363b5_22eca6fd-0374-e6ab-acbc-300b67667d3d/thumbs/inside/640x480/jpg/picture_04d14c.webp", "https://media.printables.com/media/prints/323940/images/9477465_e692dd35-eb27-2473-2759-a0d2b2f363b5_22eca6fd-0374-e6ab-acbc-300b67667d3d/picture_04d14c.jpg"),
        ("687550", "Sample fidget 03 (print in place)", "designer_18", "https://media.printables.com/media/auth/avatars/example.png", 5157, 46615, 4.7, "https://media.printables.com/media/prints/687550/images/9421681_73268e5a-c3dd-d5e7-8e84-7cc2ceeb70ce_a8808537-f6fc-27f1-4b02-9079572e6925/thumbs/inside/640x480/jpg/picture_aaf232.webp", "https://media.printables.com/media/prints/687550/images/9421681_73268e5a-c3dd-d5e7-8e84-7cc2ceeb70ce_a8808537-f6fc-27f1-4b02-9079572e6925/picture_aaf232.png"),
        ("459553", "Sample launcher 01 (print in place)", "designer_19", "https://media.printables.com/media/auth/avatars/example.png", 5471, 23332, 4.8, "https://media.printables.com/media/prints/459553/images/9771156_5be2e5d0-3e1b-c620-867a-032910e97867/thumbs/inside/640x480/jpg/picture_f1a1a0.webp", "https://media.printables.com/media/prints/459553/images/9771156_5be2e5d0-3e1b-c620-867a-032910e97867/picture_f1a1a0.jpg"),
        ("745568", "Sample bearing 01 (print in place)", "designer_20", "https://media.printables.com/media/auth/avatars/example.png", 7487, 29416, 4.8, "https://media.printables.com/media/prints/745568/images/9270637_5046d3d1-4992-7bd0-897b-c8581d0aa782/thumbs/inside/640x480/jpg/picture_d1838a.webp", "https://media.printables.com/media/prints/745568/images/9270637_5046d3d1-4992-7bd0-897b-c8581d0aa782/picture_d1838a.png"),
        ("5231", "Sample collapsing paddle 03 (print in place)", "designer_2", "https://media.printables.com/media/auth/avatars/example.png", 3502, 34605, 4.8, "https://media.printables.com/media/prints/5231/images/94524_c423f3cf-9bf4-f3ee-c474-0b53be6d7675/thumbs/inside/640x480/jpg/picture_fa8538.webp", "https://media.printables.com/media/prints/5231/images/94524_c423f3cf-9bf4-f3ee-c474-0b53be6d7675/picture_fa8538.jpg"),
        ("574618", "Sample model 14 (print in place)", "designer_21", "https://media.printables.com/media/auth/avatars/example.png", 730, 4157, 5.0, "https://media.printables.com/media/prints/574618/images/9777393_0dea056f-c3fc-d5a9-1d8d-798bd179ecbe/thumbs/inside/640x480/jpg/picture_63badc.webp", "https://media.printables.com/media/prints/574618/images/9777393_0dea056f-c3fc-d5a9-1d8d-798bd179ecbe/picture_63badc.jpg"),
        ("9358717", "Sample hand 01 (print in place)", "designer_22", "https://media.printables.com/media/auth/avatars/example.png", 4378, 26448, 5.0, "https://media.printables.com/media/prints/9686d2af-0bca-c347-f38b-062dbf7450ae/images/91729537_20f65d38-6822-2047-a15e-bc0cc67ccf05_cf272425-bd10-f43d-c818-3bf1ce074392/thumbs/inside/640x480/jpg/picture_31f7f8.webp", "https://media.printables.com/media/prints/9686d2af-0bca-c347-f38b-062dbf7450ae/images/91729537_20f65d38-6822-2047-a15e-bc0cc67ccf05_cf272425-bd10-f43d-c818-3bf1ce074392/picture_31f7f8.jpg"),
        ("214646", "Sample dragon 05 (print in place)", "designer_4", "https://media.printables.com/media/auth/avatars/example.png", 3248, 26768, 5.0, "https://media.printables.com/media/prints/214646/images/9377724_f984fcc3-3828-2306-9136-10960abe0a1e_9e1d0439-97c0-81dc-50f6-9c84d4f31cbc/thumbs/inside/640x480/jpg/picture_ebb668.webp", "https://media.printables.com/media/prints/214646/images/9377724_f984fcc3-3828-2306-9136-10960abe0a1e_9e1d0439-97c0-81dc-50f6-9c84d4f31cbc/picture_ebb668.jpg"),
        ("623017", "Sample holder 04 (print in place)", "designer_23", "https://media.printables.com/media/auth/avatars/example.png", 5259, 15013, 4.9, "https://media.printables.com/media/prints/623017/images/9166811_54a5f4a6-6596-823a-d156-20bec24787f8/thumbs/inside/640x480/jpg/picture_024faa.webp", "https://media.printables.com/media/prints/623017/images/9166811_54a5f4a6-6596-823a-d156-20bec24787f8/picture_024faa.jpg"),
        ("584277", "Sample fidget 04 (print in place)", "designer_14", "https://media.printables.com/media/auth/avatars/example.png", 3751, 25868, 4.7, "https://media.printables.com/media/prints/584277/images/9889491_b1d6c733-620e-d6b0-3253-7e536e2cf89c/thumbs/inside/640x480/jpg/picture_7fde38.webp", "https://media.printables.com/media/prints/584277/images/9889491_b1d6c733-620e-d6b0-3253-7e536e2cf89c/picture_7fde38.jpg"),
        ("729725", "Sample hinge 04 (print in place)", "designer_24", "https://media.printables.com/media/auth/avatars/example.png", 3287, 14591, 4.8, "https://media.printables.com/media/prints/729725/images/9109368_7fd5c4a1-c9a8-e81c-902e-abc6c506c3b0/thumbs/inside/640x480/jpg/picture_5be72a.webp", "https://media.printables.com/media/prints/729725/images/9109368_7fd5c4a1-c9a8-e81c-902e-abc6c506c3b0/picture_5be72a.jpg"),
        ("502907", "Sample clamp 02 (print in place)", "designer_25", "https://media.printables.com/media/auth/avatars/example.png", 5092, 13744, 4.9, "https://media.printables.com/media/prints/502907/images/9114964_7ad60e00-d9ba-3818-e1b5-f10d276ec87c/thumbs/inside/640x480/jpg/picture_d9975a.webp", "https://media.printables.com/media/prints/502907/images/9114964_7ad60e00-d9ba-3818-e1b5-f10d276ec87c/picture_d9975a.jpg"),
        ("334605", "Sample collapsing paddle 02 (print in place)", "designer_2", "https://media.printables.com/media/auth/avatars/example.png", 4234, 33611, 4.7, "https://media.printables.com/media/prints/334605/images/9798992_801e7739-fba9-083d-ee6e-160e68fba9c7/thumbs/inside/640x480/jpg/master-paddle-thumb.webp", "https://media.printables.com/media/prints/334605/images/9798992_801e7739-fba9-083d-ee6e-160e68fba9c7/master-paddle-thumb.png"),
        ("767551", "Sample checklist 01 (print in place)", "designer_26", "https://media.printables.com/media/auth/avatars/example.png", 1609, 4253, 4.7, "https://media.printables.com/media/prints/767551/images/9914333_4185cc2e-15ad-fadb-2cdb-252253489211_041ce416-d810-94b8-7818-5b3a32576929/thumbs/inside/640x480/jpg/picture_c0e242.webp", "https://media.printables.com/media/prints/767551/images/9914333_4185cc2e-15ad-fadb-2cdb-252253489211_041ce416-d810-94b8-7818-5b3a32576929/picture_c0e242.png"),
        ("12789", "Sample clip 03 (print in place)", "designer_27", "https://media.printables.com/media/auth/avatars/example.png", 5872, 22175, 4.8, "https://media.printables.com/media/prints/12789/images/968421_e0159761-fc20-65b6-0554-c49cfb207137/thumbs/inside/640x480/jpg/021a6879.webp", "https://media.printables.com/media/prints/12789/images/968421_e0159761-fc20-65b6-0554-c49cfb207137/021a6879.jpg"),
        ("7349232", "Sample model 05 (print in place)", "designer_12", "https://media.printables.com/media/auth/avatars/example.png", 1080, 7664, 4.8, "https://media.printables.com/media/prints/7349232/images/9113705_09600c30-bba4-d366-8d3a-da1d9952ba9f_3c19192b-da30-6911-7dff-e428e465558c/thumbs/inside/640x480/jpg/picture_df35d8.webp", "https://media.printables.com/media/prints/7349232/images/9113705_09600c30-bba4-d366-8d3a-da1d9952ba9f_3c19192b-da30-6911-7dff-e428e465558c/picture_df35d8.jpeg"),
        ("342289", "Sample dinosaur 01 (print in place)", "designer_28", "https://media.printables.com/media/auth/avatars/example.png", 4903, 23285, 5.0, "https://media.printables.com/media/prints/342289/images/9982933_46129e2b-4c4b-0f92-e94f-a72dd46c8ecc/thumbs/inside/640x480/jpg/picture_7a8a32.webp", "https://media.printables.com/media/prints/342289/images/9982933_46129e2b-4c4b-0f92-e94f-a72dd46c8ecc/picture_7a8a32.jpg"),
        ("889420", "Sample truck 01 (print in place)", "designer_29", "https://media.printables.com/media/auth/avatars/example.png", 4221, 16610, 4.9, "https://media.printables.com/media/prints/b1e91f10-40ba-90fe-b0b7-de1c8d431041/images/9912651_21f6c321-b35a-4e68-c31e-3882fa179c57_79de733d-ccc8-a2cc-0f9f-bbe65accd0c1/thumbs/inside/640x480/jpg/picture_5a07a9.webp", "https://media.printables.com/media/prints/b1e91f10-40ba-90fe-b0b7-de1c8d431041/images/9912651_21f6c321-b35a-4e68-c31e-3882fa179c57_79de733d-ccc8-a2cc-0f9f-bbe65accd0c1/picture_5a07a9.png"),
        ("218381", "Sample dragon 06 (print in place)", "designer_30", "https://media.printables.com/media/auth/avatars/example.png", 2669, 19600, 5.0, "https://media.printables.com/media/prints/218381/images/9620123_3ad44af2-1b70-367b-faa1-f7db538a3572_8142efab-210c-2e10-9413-119b90d16d27/thumbs/inside/640x480/jpg/picture_123ebb.webp", "https://media.printables.com/media/prints/218381/images/9620123_3ad44af2-1b70-367b-faa1-f7db538a3572_8142efab-210c-2e10-9413-119b90d16d27/picture_123ebb.jpg"),
        ("604503", "Sample gun 02 (print in place)", "designer_31", "https://media.printables.com/media/auth/avatars/example.png", 3747, 29253, 4.6, "https://media.printables.com/media/prints/604503/images/9162653_3d60227d-f8ba-05c3-c35b-299d0915e8b3_c656dab2-8bd1-14f9-50c9-9e291e4f3d44/thumbs/inside/640x480/jpg/picture_d12550.webp", "https://media.printables.com/media/prints/604503/images/9162653_3d60227d-f8ba-05c3-c35b-299d0915e8b3_c656dab2-8bd1-14f9-50c9-9e291e4f3d44/picture_d12550.png"),
        ("6869640", "Sample snake 01 (print in place)", "designer_22", "https://media.printables.com/media/auth/avatars/example.png", 2512, 25146, 4.9, "https://media.printables.com/media/prints/c8f5a617-cd6a-6013-0a8c-523f97561e22/images/93934405_7a6cdfb0-5a66-d44a-0ded-899ed93304d9_92e104e5-e262-cd51-e860-b3fe5883fb4c/thumbs/inside/640x480/jpg/picture_1ef365.webp", "https://media.printables.com/media/prints/c8f5a617-cd6a-6013-0a8c-523f97561e22/images/93934405_7a6cdfb0-5a66-d44a-0ded-899ed93304d9_92e104e5-e262-cd51-e860-b3fe5883fb4c/picture_1ef365.jpg"),
    ]

    nonisolated static let mwDragonId = "148368"

    /// Every licence kind a screen has to draw, cycled over the fixtures. Index 0 is CC0 so the first card of each site is the
    /// "nothing to warn about" case and the third is BY-NC.
    nonisolated static let mockLicences: [SiteLicence] = [
        SiteLicence(code: "CC0", name: "Public Domain (CC0)", commercialOk: true, remixOk: true, note: nil),
        SiteLicence(code: "BY", name: "Creative Commons Attribution", commercialOk: true, remixOk: true, note: "Credit the designer."),
        SiteLicence(code: "BY-NC", name: "Creative Commons Attribution-NonCommercial", commercialOk: false, remixOk: true,
                    note: "Not for commercial use. You can print it for yourself, but not sell the prints."),
        SiteLicence(code: "BY-SA", name: "Creative Commons Attribution-ShareAlike", commercialOk: true, remixOk: true, note: "Share remixes under the same licence."),
        SiteLicence(code: "BY-NC-SA", name: "Creative Commons Attribution-NonCommercial-ShareAlike", commercialOk: false, remixOk: true,
                    note: "Not for commercial use. You can print it for yourself, but not sell the prints."),
        SiteLicence(code: "BY-ND", name: "Creative Commons Attribution-NoDerivatives", commercialOk: true, remixOk: false, note: "Do not share changed versions."),
    ]

    nonisolated static let dragonLicence = SiteLicence(
        code: "SDFL", name: "Standard Digital File License", commercialOk: false, remixOk: false,
        note: "Not for commercial use. You may not sell prints of it or share the file.")

    /// The mock's idea of HIS printers and filament, the same three printers the demo hub carries.
    nonisolated static let mockSitesOverview = SitesOverview(
        sites: [SiteInfo(site: "makerworld", title: "MakerWorld", native: true, whyNot: nil, signedIn: nil, webUrl: "https://makerworld.com/en"),
                SiteInfo(site: "printables", title: "Printables", native: true, whyNot: nil, signedIn: nil, webUrl: "https://www.printables.com/"),
                SiteInfo(site: "thingiverse", title: "Thingiverse", native: true, whyNot: nil, signedIn: nil, webUrl: "https://www.thingiverse.com/"),
                SiteInfo(site: "myminifactory", title: "MyMiniFactory", native: true, whyNot: nil, signedIn: nil, webUrl: "https://www.myminifactory.com/")],
        myPrinters: [SitePrinter(id: "sv08-max", name: "SV08 Max", nozzleMm: 0.4, makerworld: nil, printables: "790"),
                     SitePrinter(id: "u1", name: "Snapmaker U1", nozzleMm: 0.4, makerworld: nil, printables: "787"),
                     SitePrinter(id: "a1", name: "Bambu A1", nozzleMm: 0.4, makerworld: "N2S", printables: "711")],
        myFilaments: [SiteFilament(material: "PLA", colour: "#FFFFFF", printerId: "sv08-max"),
                      SiteFilament(material: "PLA", colour: "#E04848", printerId: "u1"),
                      SiteFilament(material: "PETG", colour: "#1A1A1F", printerId: "u1"),
                      SiteFilament(material: "PLA", colour: "#3DC8D2", printerId: "a1")])

    /// Thingiverse stand-ins (invented, not fetched): numeric model ids, USERNAME designer ids, no print profiles.
    nonisolated static let thingiverseRows: [(String, String, String, Int, Int)] = [
        ("7633413", "Sample benchy 02", "CreativeTools", 5230, 912_400),
        ("504114", "Parametric hex drawer", "maker_anna", 1810, 120_300),
        ("9491960", "Filament spool holder for shelves", "spoolsmith", 940, 60_200),
        ("1214007", "Articulated dragon", "dragonworks", 12_400, 801_900),
    ]

    nonisolated static func thingiverseCards() -> [SiteCard] {
        thingiverseRows.map { r in
            SiteCard(site: "thingiverse", id: r.0, title: r.1, url: "https://www.thingiverse.com/thing:\(r.0)", image: nil,
                     designer: SitePerson(id: r.2, name: r.2, avatar: nil), likes: r.3, downloads: r.4, prints: nil, rating: nil,
                     multicolour: false, paid: false, badges: [], fits: nil)
        }
    }

    nonisolated static func thingiversePage(_ card: SiteCard) -> SiteModelPage {
        var page = SiteModelPage(site: "thingiverse", id: card.id, title: card.title, url: card.url, images: [], designer: card.designer,
                                 description: [.init(type: "p", text: "A model shared on Thingiverse. It comes as plain STL files with no print profile.")],
                                 licence: licence(forCard: card.id, site: "thingiverse"),
                                 stats: SiteStats(likes: card.likes, downloads: card.downloads, prints: nil, makes: nil, rating: nil, ratings: nil, comments: 0),
                                 commentsPreview: [], tags: ["test", "benchmark"], paid: false, stale: false,
                                 source: SiteSource(site: "thingiverse", url: card.url, id: card.id))
        page.profiles = []
        page.files = [SiteFile(id: "file:\(card.id)1", name: "\(siteSlug(card.title)).stl", kind: "stl", size: 1_200_000),
                      SiteFile(id: "file:\(card.id)2", name: "\(siteSlug(card.title))-plate.stl", kind: "stl", size: 800_000)]
        return page
    }

    /// MyMiniFactory stand-ins (invented): numeric ids, USERNAME designers, files that only his own session can download.
    nonisolated static func myminifactoryCards() -> [SiteCard] {
        [("586928", "Armoured knight bust", "knightsmith", 3120, 45_800), ("10904", "Modular dungeon tiles", "tilesmith", 980, 22_100)].map { r in
            SiteCard(site: "myminifactory", id: r.0, title: r.1, url: "https://www.myminifactory.com/object/3d-print-\(MockHub.siteSlug(r.1))-\(r.0)",
                     image: nil, designer: SitePerson(id: r.2, name: r.2, avatar: nil), likes: r.3, downloads: r.4, prints: nil, rating: nil,
                     multicolour: false, paid: false, badges: [], fits: nil)
        }
    }

    nonisolated static func myminifactoryPage(_ card: SiteCard) -> SiteModelPage {
        var page = SiteModelPage(site: "myminifactory", id: card.id, title: card.title, url: card.url, images: [], designer: card.designer,
                                 description: [.init(type: "p", text: "A model shared on MyMiniFactory. Its files download from your own signed-in account.")],
                                 licence: licence(forCard: card.id, site: "myminifactory"),
                                 stats: SiteStats(likes: card.likes, downloads: card.downloads, prints: nil, makes: nil, rating: nil, ratings: nil, comments: 0),
                                 commentsPreview: [], tags: ["miniature"], paid: false, stale: false,
                                 source: SiteSource(site: "myminifactory", url: card.url, id: card.id))
        page.profiles = []
        page.files = [SiteFile(id: "\(card.id)01", name: "\(siteSlug(card.title)).stl", kind: "stl", size: 3_000_000, download: "site")]
        return page
    }

    nonisolated static func mockCards(site: String) -> [SiteCard] {
        if site == "thingiverse" { return thingiverseCards() }
        if site == "myminifactory" { return myminifactoryCards() }
        var cards: [SiteCard] = printablesRows.enumerated().map { i, r in
            SiteCard(site: site, id: site == "makerworld" ? String(900_000 + i) : r.0, title: r.1,
                     url: site == "makerworld" ? "https://makerworld.com/en/models/\(900_000 + i)" : "https://www.printables.com/model/\(r.0)",
                     image: r.8, designer: SitePerson(id: r.2.lowercased(), name: r.2, avatar: r.3.isEmpty ? nil : r.3),
                     likes: r.4, downloads: r.5, prints: site == "makerworld" ? r.5 / 9 : nil, rating: r.6 > 0 ? r.6 : nil,
                     multicolour: i % 5 == 3, paid: false, badges: i % 7 == 0 ? ["featured"] : [],
                     fits: i % 3 == 2 ? nil : ["sv08-max", "u1", "a1"])
        }
        if site == "makerworld" {
            cards.insert(SiteCard(site: site, id: mwDragonId, title: "Sample dragon 02",
                                  url: "https://makerworld.com/en/models/148368",
                                  image: "https://makerworld.bblmw.com/makerworld/model/USa58655ad8bb20c/design/picture_3bb4db.jpg",
                                  designer: SitePerson(id: "9000000015", name: "maker_59",
                                                       avatar: "https://public-cdn.bblmw.com/avatar/example.png"),
                                  likes: 20228, downloads: 152874, prints: 106868, rating: 4.9, multicolour: false, paid: false,
                                  badges: ["featured"], fits: ["sv08-max"]), at: 0)
        }
        return cards
    }

    nonisolated static func mockHome(site: String) -> SiteHome {
        let tags = SiteFilter(id: "tag", title: "Model Tag", kind: .chips,
                              options: [.init(id: "featured", title: "Featured"), .init(id: "exclusive", title: "Exclusive"),
                                        .init(id: "cyberbrick", title: "CyberBrick"), .init(id: "staff_picks", title: "Staff Picks"),
                                        .init(id: "contest", title: "Contest Entries"), .init(id: "makerlab", title: "MakerLab")])
        let printers = SiteFilter(id: "printers", title: "Printer", kind: .printers)
        let nozzle = SiteFilter(id: "nozzle", title: "Nozzle Diameter", kind: .chips,
                                options: ["0.2", "0.4", "0.6", "0.8"].map { .init(id: $0, title: "\($0)mm") })
        let colour = SiteFilter(id: "colour", title: "Colour", kind: .single,
                                options: [.init(id: "single", title: "Single Colour Only"), .init(id: "multi", title: "Multi-Colour Only")])
        let time = SiteFilter(id: "time", title: "Print Time", kind: .range, min: 1, max: nil, unit: "min")
        let weight = SiteFilter(id: "weight", title: "Total Weight", kind: .range, min: 1, max: nil, unit: "g")
        let filament = SiteFilter(id: "my_filament", title: "Filter with my filaments", kind: .filament,
                                  options: [.init(id: "colour", title: "Colour Only"), .init(id: "material", title: "Filament Type Only"),
                                            .init(id: "both", title: "Both Colour & Filament Type")])
        let licence = SiteFilter(id: "licence", title: "Licence", kind: .chips,
                                 options: [.init(id: "CC0", title: "Public Domain"), .init(id: "BY", title: "BY"), .init(id: "BY-SA", title: "BY-SA"),
                                           .init(id: "BY-ND", title: "BY-ND"), .init(id: "BY-NC", title: "BY-NC"),
                                           .init(id: "BY-NC-SA", title: "BY-NC-SA"), .init(id: "BY-NC-ND", title: "BY-NC-ND")])
        if site == "myminifactory" {
            return SiteHome(chips: [SiteChip(id: "popular", title: "Popular", kind: "feed"), SiteChip(id: "newest", title: "Newest", kind: "feed"),
                                    SiteChip(id: "featured", title: "Featured", kind: "feed")],
                            sorts: [.init(id: "popularity", title: "Popular"), .init(id: "date", title: "Newest"), .init(id: "visits", title: "Most viewed")],
                            filters: [])
        }
        if site == "thingiverse" {
            return SiteHome(chips: [SiteChip(id: "popular", title: "Popular", kind: "feed"), SiteChip(id: "newest", title: "Newest", kind: "feed"),
                                    SiteChip(id: "featured", title: "Featured", kind: "feed"), SiteChip(id: "category:tools", title: "Tools", kind: "category")],
                            sorts: [.init(id: "popular", title: "Popular"), .init(id: "newest", title: "Newest"), .init(id: "makes", title: "Makes")],
                            filters: [SiteFilter(id: "tag", title: "Model tag", kind: .chips, options: [.init(id: "featured", title: "Featured")])])
        }
        if site == "makerworld" {
            // NO filament filter: MakerWorld only has it through the site's own signed-in "My Filaments" (contract).
            let chips = ["Trending", "Household", "Toys & Games", "Tools", "Hobby & DIY", "3D Printer", "Art", "Miniatures",
                         "Props & Cosplays", "Fashion", "Generative 3D Model", "Education", "Laser & Cut"]
            return SiteHome(chips: chips.map { SiteChip(id: $0 == "Trending" ? "trending" : $0.lowercased(), title: $0,
                                                       kind: $0 == "Trending" ? "feed" : "category") },
                            sorts: [.init(id: "hotScore", title: "Trending"), .init(id: "boosts", title: "Boosts"),
                                    .init(id: "newUploads", title: "Newest"), .init(id: "downloadCount", title: "Downloads"),
                                    .init(id: "likeCount", title: "Likes"), .init(id: "random", title: "Random")],
                            filters: [tags, printers, nozzle, colour, time, weight, licence])
        }
        // Printables: NO printers filter (contract change: its printer filter only matched G-code for that exact printer), a "Has
        // a ready-made print file" toggle instead, and no nozzle, colour, time or weight filter in this stand-in, so the sheet's
        // schema-driven hiding shows.
        let readyFile = SiteFilter(id: "ready_file", title: "Print file", kind: .toggle,
                                   options: [.init(id: "1", title: "Has a ready-made print file")])
        let chips = ["Trending", "Newest", "Featured", "3D Printers", "Art & Design", "Costumes & Accessories", "Fashion",
                     "Gadgets", "Healthcare", "Hobby & Makers", "Household", "Learning", "Outdoor & Garden", "Sports & Outdoor", "Toys & Games"]
        return SiteHome(chips: chips.map { SiteChip(id: $0.lowercased(), title: $0, kind: ["Trending", "Newest", "Featured"].contains($0) ? "feed" : "category") },
                        sorts: [.init(id: "trending", title: "Trending"), .init(id: "newest", title: "Newest"),
                                .init(id: "downloads", title: "Downloads"), .init(id: "likes", title: "Likes")],
                        filters: [readyFile, filament, licence])
    }

    nonisolated static let mockPageSize = 12

    func sitesOverview() async throws -> SitesOverview {
        try siteGate("makerworld")
        return Self.mockSitesOverview
    }

    func siteHome(site: String) async throws -> SiteHome {
        try siteGate(site)
        return Self.mockHome(site: site)
    }

    func siteModels(site: String, query: SiteQuery) async throws -> SiteCardPage {
        siteModelsCalls.append((site, query))
        try siteGate(site)
        if siteListViaClient {
            // MakerWorld's listing needs a cleared browser: the hub hands the call to the phone and says which page it is.
            let offset = Int(query.cursor ?? "") ?? 0
            let ctx: [String: Any] = ["offset": offset, "notes": ["Fetched through your own MakerWorld session."]]
            throw SiteClientFetch(site: site, origin: "https://makerworld.com", method: "GET",
                                  path: "/api/v1/search-service/select/design2?offset=\(offset)", kind: SiteNormaliseKind.cards.rawValue,
                                  context: try JSONSerialization.data(withJSONObject: ctx))
        }
        var cards = Self.mockCards(site: site)
        let words = query.q.lowercased().split(separator: " ").map(String.init).filter { !["in", "the", "a"].contains($0) }
        if !words.isEmpty {
            cards = cards.filter { c in words.contains { c.title.lowercased().contains($0) } }
        }
        if let chip = query.chip, chip != "trending", let n = Self.mockHome(site: site).chips.firstIndex(where: { $0.id == chip }) {
            // A category is a deterministic slice, so changing chip visibly changes the grid.
            cards = cards.enumerated().filter { ($0.offset + n) % 3 != 0 }.map(\.element)
        }
        switch query.sort {
        case "likeCount", "likes": cards.sort { ($0.likes ?? 0) > ($1.likes ?? 0) }
        case "downloadCount", "downloads": cards.sort { ($0.downloads ?? 0) > ($1.downloads ?? 0) }
        case "newUploads", "newest": cards.reverse()
        default: break
        }
        if query.filters["colour"] == "multi" { cards = cards.filter { $0.multicolour == true } }
        if query.filters["colour"] == "single" { cards = cards.filter { $0.multicolour != true } }
        if let lic = query.filters["licence"], !lic.isEmpty {
            let wanted = Set(lic.split(separator: ",").map(String.init))
            cards = cards.filter { wanted.contains(Self.licence(forCard: $0.id, site: site).code ?? "") }
        }
        let start = Int(query.cursor ?? "") ?? 0
        let page = Array(cards.dropFirst(start).prefix(Self.mockPageSize))
        let next = start + page.count < cards.count ? String(start + page.count) : nil
        var notes: [String] = []
        if site == "makerworld", let p = query.filters["printers"], p.split(separator: ",").contains(where: { $0 == "sv08-max" || $0 == "u1" }) {
            notes.append("MakerWorld has no SV08 Max or Snapmaker U1 profiles; showing models with a print profile PrinterPilot can adapt.")
        }
        return SiteCardPage(items: page, cursor: next, total: cards.count, stale: false, notes: notes.isEmpty ? nil : notes)
    }

    nonisolated static func licence(forCard id: String, site: String) -> SiteLicence {
        if site == "makerworld" && id == mwDragonId { return dragonLicence }
        let cards = mockCards(site: site)
        let i = cards.firstIndex { $0.id == id } ?? 0
        return mockLicences[(site == "makerworld" ? i - 1 + mockLicences.count : i) % mockLicences.count]
    }

    func siteModel(site: String, id: String) async throws -> SiteModelPage {
        siteModelCalls.append((site, id))
        try siteGate(site)
        if siteModelViaClient {
            throw SiteClientFetch(site: site, origin: site == "makerworld" ? "https://makerworld.com" : "https://www.printables.com",
                                  method: "GET", path: "/api/v1/design-service/design/\(id)", body: nil, kind: SiteNormaliseKind.model.rawValue)
        }
        guard let page = Self.mockPage(site: site, id: id) else { throw HubError.notFound }
        siteRecentCards.removeAll { $0.id == page.id && $0.site == page.site }
        siteRecentCards.insert(page.card, at: 0)
        return page
    }

    nonisolated static func mockPage(site: String, id: String) -> SiteModelPage? {
        guard let card = mockCards(site: site).first(where: { $0.id == id }) else { return nil }
        if site == "thingiverse" { return thingiversePage(card) }
        if site == "myminifactory" { return myminifactoryPage(card) }
        if site == "makerworld" && id == mwDragonId { return dragonPage(card) }
        let row = printablesRows.first { $0.1 == card.title }
        let full = row?.8 ?? card.image ?? ""
        let others = printablesRows.filter { $0.2 == card.designer?.name && $0.1 != card.title }.prefix(3).map { SiteImage(url: $0.8, thumb: $0.7) }
        let images = [SiteImage(url: full, thumb: card.image)] + others
        let lic = licence(forCard: id, site: site)
        let desc: [SiteBlock] = [
            .init(type: "p", text: "\(card.title) prints in one go with every moving part already assembled. No supports, no glue, no hardware."),
            .init(type: "h", text: "Print settings"),
            .init(type: "li", text: "0.2 mm layers, 15% infill, 2 walls."),
            .init(type: "li", text: "PLA or PETG. Keep the first layer slow so the hinges do not fuse."),
            .init(type: "li", text: "Break it free gently with a twist once it has cooled."),
            .init(type: "img", url: images.last?.url),
            .init(type: "h", text: "Notes"),
            .init(type: "p", text: "If the parts are stiff, your printer is over-extruding slightly. Lower the flow by 2-3% and print it again."),
            .init(type: "p", text: "Thanks to everyone who posted a make. Photos of yours are always welcome in the comments."),
            .init(type: "p", text: "Remixes are welcome within the licence."),
        ]
        let stats = SiteStats(likes: card.likes, downloads: card.downloads, prints: card.prints, makes: (card.likes ?? 0) / 40,
                              rating: card.rating, ratings: (card.likes ?? 0) / 25, comments: 8)
        var page = SiteModelPage(site: site, id: id, title: card.title, url: card.url, images: images, designer: card.designer,
                                 description: desc, licence: lic, stats: stats, commentsPreview: Array(mockComments(id).prefix(3)),
                                 tags: ["print in place", "fidget", "no supports"], paid: false, stale: false,
                                 source: SiteSource(site: site, url: card.url, id: id))
        if site == "makerworld" {
            page.profiles = [
                SiteProfile(id: "\(id)01", title: "Bambu A1 0.4 nozzle, 0.2 mm layer", printer: "Bambu Lab A1", nozzleMm: 0.4, seconds: 5_400,
                            grams: 38, plates: 1, colours: [SiteColour(material: "PLA", colour: "#3DC8D2")], needsAms: false,
                            matches: SiteMatch(printerId: "a1", filament: true), photo: card.image),
                SiteProfile(id: "\(id)02", title: "P1S fast, 0.24 mm", printer: "Bambu Lab P1S", nozzleMm: 0.4, seconds: 3_900, grams: 41, plates: 1,
                            colours: [SiteColour(material: "PLA", colour: "#FFFFFF")], needsAms: false, matches: SiteMatch(printerId: nil, filament: true, fits: ["sv08-max", "u1"])),
            ]
        } else {
            page.files = [
                SiteFile(id: "\(id)-stl", name: "\(siteSlug(card.title)).stl", kind: "stl", size: 2_410_000),
                SiteFile(id: "\(id)-3mf", name: "\(siteSlug(card.title)).3mf", kind: "3mf", size: 3_860_000),
                SiteFile(id: "\(id)-gcode", name: "\(siteSlug(card.title))_0.4n_0.2mm_PLA_SV08MAX_1h12m.gcode", kind: "gcode", size: 5_120_000,
                         printer: "SV08 Max", seconds: 4_320, grams: 31),
            ]
        }
        return page
    }

    nonisolated static func siteSlug(_ s: String) -> String {
        let kept = s.lowercased().unicodeScalars.map { CharacterSet.alphanumerics.contains($0) ? Character($0) : "-" }
        return String(kept).split(separator: "-").joined(separator: "-").prefix(40).description
    }

    /// The real "Sample dragon 02": four of its fifteen real print profiles, its real pictures and its real licence.
    nonisolated static func dragonPage(_ card: SiteCard) -> SiteModelPage {
        let base = "https://makerworld.bblmw.com/makerworld/model/USa58655ad8bb20c"
        let pics = ["design/2024-08-11_750c66da2ec37.jpg", "design/2024-08-11_918f554f74cd8.jpg", "design/2024-08-11_e88671b76bdf8.jpg",
                    "design/2024-08-11_149d0edb282d3.jpg", "design/2024-08-11_907640d8da837.jpg", "design/2024-08-11_7da2c7f293974.jpg"]
        func p(_ id: String, _ title: String, _ printer: String, _ secs: Double, _ grams: Double, _ colours: [(String, String)],
               _ ams: Bool, _ match: String?, _ photo: String) -> SiteProfile {
            SiteProfile(id: id, title: title, printer: printer, nozzleMm: 0.4, seconds: secs, grams: grams, plates: 1,
                        colours: colours.map { SiteColour(material: $0.0, colour: $0.1) }, needsAms: ams,
                        matches: SiteMatch(printerId: match, filament: colours.allSatisfy { $0.0 == "PLA" }), photo: "\(base)/\(photo)")
        }
        return SiteModelPage(
            site: "makerworld", id: mwDragonId, title: "Sample dragon 02", url: card.url,
            images: pics.map { SiteImage(url: "\(base)/\($0)", thumb: "\(base)/\($0)") }, designer: card.designer,
            description: [.init(type: "p", text: "Sample dragon 02, a made-up description.")],
            licence: dragonLicence,
            stats: SiteStats(likes: 20228, downloads: 152874, prints: 106868, makes: 1830, rating: 4.9, ratings: 3412, comments: 11899),
            profiles: [
                p("381359", "Sample stand 02", "Bambu Lab P1S", 10145, 41, [("PLA", "#EFEFEF")],
                  false, nil, "9000000015/instance/2024-08-11_750c66da2ec37.jpg"),
                p("6138935", "Sample model 02", "Bambu Lab A1", 20528, 52, [("PLA", "#E4BD68"), ("PLA", "#FFFFFF")],
                  true, "a1", "9000000015/instance/2024-08-11_750c66da2ec37.jpg"),
                p("9891168", "Sample dragon 01", "Bambu Lab P1S", 10860, 47,
                  [("PLA", "#FFFFFF"), ("PLA", "#FF6A13"), ("PLA", "#0086D6")], true, nil, "9000000016/instance/2025-05-26_182b13757ef0c8.jpg"),
                p("996781", "Sample model 03", "Bambu Lab A1 mini", 7804, 22,
                  [("PLA", "#EFEFEF")], false, nil, "9000000017/instance/2024-08-15_63336f4a74b87.jpg"),
            ],
            commentsPreview: Array(mockComments(mwDragonId).prefix(3)), tags: ["dragon", "art", "toy"], paid: false, stale: false,
            source: SiteSource(site: "makerworld", url: card.url, id: mwDragonId))
    }

    nonisolated static func mockComments(_ id: String) -> [SiteComment] {
        let rows: [(String, String, Bool)] = [
            ("Ana_prints", "Printed perfectly first time on my A1. Everything moves straight off the plate.", true),
            ("TomB", "Took two goes: my first layer was too squished and the hinge fused. Lowered the flow and it was fine.", false),
            ("maker_kai", "My kids love it. Printed three in different colours.", true),
            ("GrumpyGears", "Nice model. Would love a version with a slightly bigger clearance for 0.6 nozzles.", false),
            ("Lou", "Great design, thank you for sharing.", false),
            ("petg_pete", "Works in PETG too, slightly stiffer.", true),
            ("Marta3D", "Rated 5 stars, printed for a school fair.", true),
            ("nozzlehead", "Scaled to 80% and it still worked.", false),
        ]
        return rows.enumerated().map { i, r in
            SiteComment(id: "\(id)-c\(i)", author: SitePerson(id: r.0.lowercased(), name: r.0), text: r.1,
                        rating: r.2 ? 5 : nil, isMake: r.2, images: [], created: "2026-10-\(String(format: "%02d", 18 - i))T12:00:00Z")
        }
    }

    /// The dragon is 42 cm long: it fits the SV08 Max and nothing else he has. Everything else fits all three.
    func siteFits(site: String, id: String) async throws -> SiteFits {
        try siteGate(site)
        if site == "makerworld" && id == Self.mwDragonId {
            return SiteFits(printers: [
                SiteFit(printerId: "sv08-max", name: "SV08 Max", verdict: .fits, copies: 1, basis: "420 x 96 x 60 mm on a 500 x 500 mm bed."),
                SiteFit(printerId: "u1", name: "Snapmaker U1", verdict: .tooBig, copies: nil, basis: "It is 420 mm long and the U1's bed is 270 mm."),
                SiteFit(printerId: "a1", name: "Bambu A1", verdict: .tooBig, copies: nil, basis: "It is 420 mm long and the A1's bed is 256 mm."),
            ], headline: "Fits your SV08 Max")
        }
        guard Self.mockPage(site: site, id: id) != nil else { throw HubError.notFound }
        if site == "myminifactory" {
            throw SiteBackedOff(error: "MyMiniFactory only gives a file to a signed-in account, so the fit can be checked once you have downloaded it.",
                                fix: "", fallbackUrl: nil)
        }
        return SiteFits(printers: [
            SiteFit(printerId: "sv08-max", name: "SV08 Max", verdict: .fits, copies: 25, basis: nil),
            SiteFit(printerId: "u1", name: "Snapmaker U1", verdict: .fits, copies: 9, basis: nil),
            SiteFit(printerId: "a1", name: "Bambu A1", verdict: .unknown, copies: nil, basis: "Not measured yet."),
        ], headline: "Fits your SV08 Max \u{00B7} U1")
    }

    func siteComments(site: String, id: String, cursor: String?) async throws -> SiteCommentPage {
        try siteGate(site)
        return SiteCommentPage(items: Self.mockComments(id), cursor: nil)
    }

    func siteDesigner(site: String, id: String, cursor: String?) async throws -> SiteDesignerPage {
        try siteGate(site)
        let cards = Self.mockCards(site: site)
        let theirs = cards.filter { $0.designer?.id == id }
        guard let first = theirs.first, var person = first.designer else { throw HubError.notFound }
        person.followers = (first.likes ?? 0) / 3
        person.modelsCount = theirs.count
        return SiteDesignerPage(designer: person, items: theirs, cursor: nil)
    }

    func siteMine(site: String, kind: SiteMineKind, cursor: String?, collection: String?) async throws -> SiteCardPage {
        try siteGate(site)
        // Thingiverse has no lists of his in this app: the hub answers 404 "on Thingiverse".
        if site == "thingiverse" || site == "myminifactory" { throw HubError.notFound }
        // MakerWorld collections are folders first, then one folder's models (as the hub does).
        if site == "makerworld", kind == .collections {
            if let collection {
                // The page's position travels in the context, as the hub sends it, so paging a folder moves on.
                let offset = Int(cursor ?? "0") ?? 0
                throw SiteClientFetch(site: site, origin: "https://makerworld.com", method: "GET",
                                      path: "/api/v1/design-service/favorites/\(collection)/designs?offset=\(offset)&limit=20",
                                      kind: SiteNormaliseKind.cards.rawValue,
                                      context: Data(#"{"offset":\#(offset),"mine":"collection"}"#.utf8))
            }
            throw SiteClientFetch(site: site, origin: "https://makerworld.com", method: "GET",
                                  path: "/api/v1/design-service/my/favorites/listlite", kind: SiteNormaliseKind.collections.rawValue)
        }
        // Always the phone's session: the hub cannot see his likes.
        let path = site == "makerworld" ? "/api/v1/user-service/my/\(kind.rawValue)" : "/graphql/"
        throw SiteClientFetch(site: site, origin: site == "makerworld" ? "https://makerworld.com" : "https://www.printables.com",
                              method: site == "makerworld" ? "GET" : "POST", path: path,
                              body: site == "makerworld" ? nil : #"{"operationName":"Mine","variables":{"kind":"\#(kind.rawValue)"}}"#,
                              kind: SiteNormaliseKind.cards.rawValue)
    }

    func siteNormalise(site: String, kind: SiteNormaliseKind, payload: Data, context: Data) async throws -> Data {
        let ctx = (try? JSONSerialization.jsonObject(with: context)) as? [String: Any] ?? [:]
        siteNormaliseCalls.append((site, kind, payload, ctx))
        try siteGate(site)
        let enc = HubCoding.makeEncoder()
        switch kind {
        case .collections:
            let folders = [SiteCollection(id: "11", title: "Benchy tests", count: 7, image: nil, private: nil),
                           SiteCollection(id: "12", title: "Gridfinity", count: 1, image: nil, private: true)]
            return try enc.encode(SiteCardPage(items: [], total: folders.count, collections: folders))
        case .cards:
            // As the hub does (service.py): the page's position comes from the 409's context, defaulting to 0.
            let offset = (ctx["offset"] as? NSNumber)?.intValue ?? 0
            let all = Self.mockCards(site: site)
            let page = Array(all.dropFirst(offset).prefix(Self.mockPageSize))
            let next = offset + page.count < all.count ? String(offset + page.count) : nil
            return try enc.encode(SiteCardPage(items: page, cursor: next, notes: ctx["notes"] as? [String]))
        case .model:
            let id = ctx["id"] as? String ?? Self.mwDragonId
            guard let page = Self.mockPage(site: site, id: id) else { throw HubError.notFound }
            return try enc.encode(page)
        case .comments: return try enc.encode(SiteCommentPage(items: Self.mockComments(ctx["id"] as? String ?? "x"), cursor: nil))
        case .download: return try JSONSerialization.data(withJSONObject: ["download_url": "https://makerworld.bblmw.com/mock/model.3mf"])
        }
    }

    func siteRecent() async throws -> [SiteCard] {
        if siteHubDown { throw HubError.transport("The Internet connection appears to be offline.") }
        if sitesUnavailable { throw HubError.notFound }
        return siteRecentCards
    }

    /// Like the hub: Printables needs nothing, MakerWorld needs the signed link the phone fetched (else `409 fetch_via_client`).
    func siteMeasure(site: String, id: String, request: SiteAddRequest) async throws -> SiteMeasured {
        siteMeasureCalls.append((site, id, request))
        try siteGate(site)
        guard Self.mockPage(site: site, id: id) != nil else { throw HubError.notFound }
        if siteMeasureRefuses { throw HubError.server(status: 422, message: "That model has several plates, so it cannot be measured.") }
        if site == "makerworld" && request.downloadUrl == nil {
            let ctx = try? JSONSerialization.data(withJSONObject: ["profile_id": request.profileId ?? "p1"])
            throw SiteClientFetch(site: "makerworld", origin: "https://makerworld.com", method: "GET",
                                  path: "/api/v1/design-service/instance/\(request.profileId ?? "p1")/f3mf?type=download",
                                  body: nil, kind: SiteNormaliseKind.download.rawValue, context: ctx)
        }
        return SiteMeasured(path: "/mock/measured/\(site)-\(id).3mf", name: "\(id).3mf", fileId: request.fileId)
    }

    func siteAdd(site: String, id: String, request: SiteAddRequest) async throws -> LibraryItem {
        siteAddCalls.append((site, id, request))
        try siteGate(site)
        guard let page = Self.mockPage(site: site, id: id) else { throw HubError.notFound }
        if site == "myminifactory" {
            // The contract: a key cannot download from MyMiniFactory, so add is a 403 `sign_in` with the model's page.
            throw SiteBackedOff(error: "MyMiniFactory gives its files only to a signed-in account, so download it on its page: sign in there, tap Download, and PrinterPilot keeps the file in your Library.",
                                fix: "Open it on MyMiniFactory, sign in, and tap Download.", fallbackUrl: page.url)
        }
        if site == "makerworld" {
            // The contract: MakerWorld needs the signed address the phone fetched in its own session, on the site's host.
            guard let u = request.downloadUrl.flatMap(URL.init(string:)), u.scheme == "https",
                  u.host?.hasSuffix("bblmw.com") == true || u.host?.hasSuffix("makerworld.com") == true else {
                throw HubError.server(status: 422, message: "MakerWorld downloads need the file address from your own signed-in session.")
            }
        }
        let ext: String = {
            if let f = page.files?.first(where: { $0.id == request.fileId }) { return (f.name as NSString).pathExtension }
            return "3mf"
        }()
        let filename = "\(Self.siteSlug(page.title)).\(ext)"
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pp-mock-site-\(UUID().uuidString)-\(filename)")
        try Data(repeating: 0x20, count: 2048).write(to: tmp)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let origin = ModelOrigin(clientId: "site-\(site)-\(id)-\(request.fileId ?? request.profileId ?? "default")", kind: "file",
                                 filename: filename, sourceUrl: page.url, sourceSite: ModelSite(rawValue: site)?.title ?? "Printables",
                                 title: page.title, author: page.designer?.name, license: page.licence?.code,
                                 thumbnailUrl: page.images?.first?.thumb)
        return try await importModel(fileURL: tmp, origin: origin)
    }

    /// For tests: how the mock answers the site routes.
    func configureSites(unavailable: Bool = false, modelViaClient: Bool = false, listViaClient: Bool = false, backedOff: Bool = false,
                        hubDown: Bool = false) {
        siteListViaClient = listViaClient
        siteHubDown = hubDown
        sitesUnavailable = unavailable
        siteModelViaClient = modelViaClient
        siteBackedOff = backedOff
    }

    func configureSiteMeasure(refuses: Bool) { siteMeasureRefuses = refuses }

    private func siteGate(_ site: String) throws {
        if siteHubDown { throw HubError.transport("The Internet connection appears to be offline.") }
        if sitesUnavailable { throw HubError.notFound }
        if siteBackedOff {
            throw SiteBackedOff(error: "\(ModelSite(rawValue: site)?.title ?? "MakerWorld") asked PrinterPilot to slow down.",
                                fix: "It will try again in 15 minutes. Until then, browse it on the website.",
                                fallbackUrl: site == "makerworld" ? "https://makerworld.com/en" : ModelSite(rawValue: site)?.homeURL.absoluteString)
        }
    }
}
